"""Redaction for logs and error messages: no tokens, secrets or account numbers."""

import logging
import re

from app.config import get_settings

_PATTERNS = [
    # Plaid access, public and link tokens
    (re.compile(r"\b(access|public|link)-(sandbox|development|production)-[0-9a-f-]{8,}\b", re.I), r"\1-\2-[REDACTED]"),
    # Fernet ciphertext (our encrypted tokens)
    (re.compile(r"\bgAAAAA[0-9A-Za-z_\-=]{20,}"), "[REDACTED-CIPHERTEXT]"),
    # Long digit runs: account and routing numbers. Masks (last 4 digits) are kept.
    (re.compile(r"\b\d{6,}\b"), "[REDACTED-NUMBER]"),
    # key=value or "key": "value" pairs that look secret
    (
        re.compile(r'(?i)("?(?:secret|access_token|public_token|password|api[_-]?key|client_id)"?\s*[:=]\s*"?)[^"\s,}]+'),
        r"\1[REDACTED]",
    ),
]


def redact(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    try:
        s = get_settings()
        for value in (s.secret_key, s.token_encryption_key, s.plaid_secret):
            if value:
                text = text.replace(value, "[REDACTED]")
    except Exception:  # settings may be unavailable while starting up
        pass
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            # Its formatter unpacks args, so redact each one in place.
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        else:
            record.msg = redact(record.getMessage())
            record.args = None
        if record.exc_info and record.exc_info[1] is not None:
            import traceback

            record.exc_text = redact("".join(traceback.format_exception(*record.exc_info)))
            record.exc_info = None
        return True


def install() -> None:
    """Attach the filter to every handler so third-party logs are redacted too."""
    flt = RedactingFilter()
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=logging.INFO)
    for logger in [root, *(logging.getLogger(n) for n in ("uvicorn", "uvicorn.error", "uvicorn.access"))]:
        for handler in logger.handlers:
            if not any(isinstance(f, RedactingFilter) for f in handler.filters):
                handler.addFilter(flt)
