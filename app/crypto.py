"""Encryption of Plaid access tokens at rest (Fernet: AES-128-CBC + HMAC-SHA256)."""

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


def _fernet() -> Fernet:
    return Fernet(get_settings().token_encryption_key.encode())


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken:
        # Don't include either value in the message.
        raise ValueError("Could not decrypt a stored token. Is TOKEN_ENCRYPTION_KEY the key it was saved with?") from None


def new_key() -> str:
    return Fernet.generate_key().decode()
