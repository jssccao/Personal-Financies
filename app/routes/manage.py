"""Settings (manual values) and Categories (rules) pages."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import categories as category_ops
from app import cleaning, feed, settings_store
from app.auth import User, current_user, require_csrf
from app.config import Settings, get_settings
from app.db import get_session
from app.models import Account, Category, CategoryRule
from app.templating import templates

router = APIRouter()


# -- settings --------------------------------------------------------------------

def _settings_context(session: Session, settings: Settings) -> dict:
    labels = dict(settings_store.FIELDS)
    labels["income_me"] = (f"{settings.me_name}: monthly income", labels["income_me"][1])
    labels["income_husband"] = (f"{settings.husband_name}: monthly income", labels["income_husband"][1])
    mortgage = session.scalar(
        select(Account).where(Account.type == "loan", Account.hidden.is_(False), Account.subtype == "mortgage")
    )
    return {"labels": labels, "values": {k: (r.value if (r := session.get(settings_store.Setting, k)) else "") for k in labels},
            "mortgage": mortgage}


@router.get("/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    ctx = _settings_context(session, settings)
    return templates.TemplateResponse(request, "settings.html", {
        "user": user, "nonce": request.state.nonce, "settings": settings, "errors": {},
        "saved": request.query_params.get("saved") == "1", **ctx,
    })


@router.post("/settings", response_class=HTMLResponse)
async def settings_save(
    request: Request,
    user: User = Depends(require_csrf),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):  # noqa: ANN201
    form = await request.form()
    errors = {}
    values = {}
    for key in settings_store.FIELDS:
        raw = str(form.get(key, "")).strip()
        values[key] = raw
        if raw:
            try:
                n = float(raw.replace(",", "").replace("$", "").replace("%", ""))
                if n < 0:
                    raise ValueError
            except ValueError:
                errors[key] = "Enter a number, like 7600 or 7,600."
    if errors:
        ctx = _settings_context(session, settings)
        ctx["values"] = values
        return templates.TemplateResponse(request, "settings.html", {
            "user": user, "nonce": request.state.nonce, "settings": settings, "errors": errors, "saved": False, **ctx,
        }, status_code=400)
    for key, raw in values.items():
        settings_store.set_value(session, key, raw)
    session.commit()
    return RedirectResponse("/settings?saved=1", status_code=303)


# -- categories ------------------------------------------------------------------------

UNC_RANGES = {"ytd": "Year to date", "30d": "Last 30 days", "3m": "Last 3 months", "12m": "Last 12 months",
              "3y": "Last 3 years"}


def unc_since(key: str, today):  # noqa: ANN001, ANN201
    """First day included for a 'Needs a category' date range."""
    from datetime import date, timedelta

    if key == "ytd":
        return date(today.year, 1, 1)
    if key == "30d":
        return today - timedelta(days=29)
    if key == "3m":
        return feed.start_date(today, months=2)  # this month and the two before
    if key == "12m":
        return feed.start_date(today, months=11)
    return date(today.year - 3, today.month, 1)


@router.get("/categories", response_class=HTMLResponse)
def categories_page(
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    from datetime import date

    # A-Z (ignoring capitals) in every category menu on the page
    cats = sorted((c.name for c in session.scalars(select(Category))), key=str.casefold)
    rules = session.scalars(select(CategoryRule).order_by(CategoryRule.priority.desc(), CategoryRule.pattern)).all()
    since_key = request.query_params.get("since", "ytd")
    if since_key not in UNC_RANGES:
        since_key = "ytd"
    unc = cleaning.uncategorized_merchants(session, since=unc_since(since_key, date.today()))
    unc_all = cleaning.uncategorized_merchants(session) if since_key != "3y" else unc
    q = request.query_params.get("q", "").strip()[:100]
    mq = request.query_params.get("m", "").strip()[:100]
    found = [{"id": t.id, "date": t.date, "amount": t.amount, "merchant": t.merchant, "description": t.name,
              "account": cleaning.account_label(t.account), "owner": t.account.owner, "category": t.category,
              "excluded": t.excluded, "reason": t.exclude_reason, "manual": t.manual_category, "pending": t.pending,
              "source": t.category_source}
             for t in cleaning.find_transactions(session, q)] if q else []
    return templates.TemplateResponse(request, "categories.html", {
        "user": user, "nonce": request.state.nonce,
        "categories": cats,
        "uncategorized": unc,
        "unc_ranges": UNC_RANGES, "since": since_key, "q": q, "found": found,
        "mq": mq, "mfound": cleaning.search_merchants(session, mq) if mq else [],
        "by_hand": [{"id": t.id, "date": t.date, "amount": t.amount, "merchant": t.merchant, "description": t.name,
                     "account": cleaning.account_label(t.account), "owner": t.account.owner,
                     "manual": t.manual_category} for t in cleaning.set_by_hand(session)],
        "unc_outside": len(unc_all) - len(unc),
        "usage": category_ops.usage(session),
        "labels": {"me": settings.me_name, "husband": settings.husband_name, "joint": "Joint"},
        "merchants": cleaning.top_merchants(session, feed.start_date(date.today(), months=3)),
        "rules": rules,
    })


class RuleIn(BaseModel):
    pattern: str = Field(min_length=2, max_length=200)
    category: str = Field(min_length=1, max_length=50)
    priority: int = Field(default=60, ge=0, le=1000)
    # Chosen for one merchant: make sure the rule wins over broader rules.
    merchant: bool = False


@router.post("/api/rules")
def rule_create(body: RuleIn, user: User = Depends(require_csrf), session: Session = Depends(get_session)) -> dict:
    pattern = body.pattern.strip()
    pattern = pattern if pattern.startswith("re:") else pattern.lower()
    if pattern.startswith("re:"):
        import re

        try:
            re.compile(pattern[3:])
        except re.error:
            raise HTTPException(400, "That regular expression isn't valid.") from None
    category = body.category.strip()
    if category.lower() == cleaning.UNCATEGORIZED.lower():
        raise HTTPException(400, "Pick a category (or Exclude).")
    if category.lower() == cleaning.EXCLUDE.lower():
        category = cleaning.EXCLUDE
    else:
        existing = {c.name.lower(): c.name for c in session.scalars(select(Category))}
        if category.lower() in existing:
            category = existing[category.lower()]
        else:
            session.add(Category(name=category, sort=100))
            category_ops.created(session, category)
    # Replace an existing rule with the same pattern rather than stacking them.
    for old in session.scalars(select(CategoryRule).where(CategoryRule.pattern == pattern)):
        session.delete(old)
    session.flush()
    priority = cleaning.priority_to_win(session, pattern, body.priority) if body.merchant else body.priority
    session.add(CategoryRule(pattern=pattern, category=category, priority=priority))
    session.flush()
    changed = cleaning.reclassify(session)
    from app.models import Transaction

    kept = sum(1 for t in session.scalars(select(Transaction).where(Transaction.manual_category.is_not(None)))
               if cleaning.merchant_key(t.merchant) == pattern) if body.merchant else 0
    session.commit()
    return {"pattern": pattern, "category": category, "changed": changed, "kept": kept}


@router.post("/api/rules/{rule_id}/delete")
def rule_delete(rule_id: int, user: User = Depends(require_csrf), session: Session = Depends(get_session)) -> dict:
    rule = session.get(CategoryRule, rule_id)
    if rule is None:
        raise HTTPException(404, "No such rule.")
    session.delete(rule)
    session.flush()
    changed = cleaning.reclassify(session)
    session.commit()
    return {"changed": changed}


class RenameIn(BaseModel):
    old: str = Field(min_length=1, max_length=50)
    new: str = Field(min_length=1, max_length=50)


@router.post("/api/categories/rename")
def category_rename(body: RenameIn, user: User = Depends(require_csrf), session: Session = Depends(get_session)) -> dict:
    try:
        out = category_ops.rename(session, body.old, body.new)
    except category_ops.CategoryError as e:
        raise HTTPException(400, str(e)) from None
    session.commit()
    return out


class DeleteIn(BaseModel):
    name: str = Field(min_length=1, max_length=50)


@router.post("/api/categories/delete")
def category_delete(body: DeleteIn, user: User = Depends(require_csrf), session: Session = Depends(get_session)) -> dict:
    try:
        out = category_ops.delete(session, body.name)
    except category_ops.CategoryError as e:
        raise HTTPException(400, str(e)) from None
    session.commit()
    return out


class TxCategoryIn(BaseModel):
    category: str | None = Field(default=None, max_length=50)  # None: back to automatic


@router.post("/api/transactions/{tx_id}/category")
def transaction_category(
    tx_id: int, body: TxCategoryIn, user: User = Depends(require_csrf), session: Session = Depends(get_session)
) -> dict:
    """Categorize one transaction by hand, or (category null) hand it back to the rules."""
    from app.models import Transaction

    t = session.get(Transaction, tx_id)
    if t is None:
        raise HTTPException(404, "No such transaction.")
    if body.category is None or not body.category.strip():
        t.manual_category = None
        t.manual_set_at = None
    else:
        try:
            t.manual_category = category_ops.resolve(session, body.category)
        except category_ops.CategoryError as e:
            raise HTTPException(400, str(e)) from None
        from datetime import datetime, timezone

        t.manual_set_at = datetime.now(timezone.utc)
    session.flush()
    cleaning.reclassify(session)
    session.commit()
    return {"category": t.category, "excluded": t.excluded, "manual": t.manual_category}
