"""Accounts page: link, reconnect and remove bank logins; set account owners."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import linking, sync
from app.investments import allocation
from app.auth import User, current_user, require_csrf
from app.config import Settings, get_settings
from app.db import get_session
from app.models import Account, PlaidItem
from app.plaid_client import LINK_KINDS, PlaidClient, PlaidError, get_plaid
from app.templating import templates

router = APIRouter()


def _plaid_http_error(e: PlaidError) -> HTTPException:
    msg = "Your bank needs you to log in again." if e.needs_reauth else f"Plaid error {e.error_code}: {e.message}"
    return HTTPException(502 if e.status != 400 else 400, msg)


def _item(session: Session, item_id: int) -> PlaidItem:
    item = session.get(PlaidItem, item_id)
    if item is None:
        raise HTTPException(404, "No such linked login.")
    return item


@router.get("/accounts", response_class=HTMLResponse)
def accounts_page(
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    items = session.scalars(
        select(PlaidItem).options(selectinload(PlaidItem.accounts)).order_by(PlaidItem.institution_name)
    ).all()
    return templates.TemplateResponse(
        request,
        "accounts.html",
        {
            "user": user,
            "items": items,
            "settings": settings,
            "nonce": request.state.nonce,
            "last_sync": sync.last_run(session),
            "allocation": allocation,
            "labels": {"me": settings.me_name, "husband": settings.husband_name, "joint": "Joint"},
        },
    )


@router.get("/link/oauth", response_class=HTMLResponse)
def oauth_return(request: Request, user: User = Depends(current_user)) -> HTMLResponse:
    """Banks that use OAuth send you back here to finish linking."""
    return templates.TemplateResponse(request, "oauth.html", {"user": user, "nonce": request.state.nonce})


class LinkTokenIn(BaseModel):
    kind: Literal["bank", "investments", "loan"] | None = None
    item_id: int | None = None  # set to reconnect an existing login


@router.post("/api/link/token")
def link_token(
    body: LinkTokenIn,
    user: User = Depends(require_csrf),
    session: Session = Depends(get_session),
    plaid: PlaidClient = Depends(get_plaid),
) -> dict:
    try:
        if body.item_id is not None:
            item = _item(session, body.item_id)
            token = plaid.create_link_token(user.person, access_token=linking.access_token(item))
        else:
            token = plaid.create_link_token(user.person, kind=body.kind or "bank")
    except PlaidError as e:
        raise _plaid_http_error(e) from None
    return {"link_token": token}


class ExchangeIn(BaseModel):
    public_token: str


@router.post("/api/link/exchange")
def link_exchange(
    body: ExchangeIn,
    user: User = Depends(require_csrf),
    session: Session = Depends(get_session),
    plaid: PlaidClient = Depends(get_plaid),
) -> dict:
    try:
        return linking.link_new_item(session, plaid, user.person, body.public_token)
    except PlaidError as e:
        raise _plaid_http_error(e) from None


@router.post("/api/items/{item_id}/reconnected")
def item_reconnected(
    item_id: int,
    user: User = Depends(require_csrf),
    session: Session = Depends(get_session),
    plaid: PlaidClient = Depends(get_plaid),
) -> dict:
    try:
        linking.mark_reconnected(session, plaid, _item(session, item_id))
    except PlaidError as e:
        raise _plaid_http_error(e) from None
    return {"ok": True}


@router.post("/api/items/{item_id}/refresh")
def item_refresh(
    item_id: int,
    user: User = Depends(require_csrf),
    session: Session = Depends(get_session),
    plaid: PlaidClient = Depends(get_plaid),
) -> dict:
    item = _item(session, item_id)
    try:
        linking.refresh_accounts(session, plaid, item)
        session.commit()
    except PlaidError:
        pass  # recorded on the item; the page shows it
    return {"status": item.status, "error": item.last_error}


@router.post("/api/items/{item_id}/remove")
def item_remove(
    item_id: int,
    user: User = Depends(require_csrf),
    session: Session = Depends(get_session),
    plaid: PlaidClient = Depends(get_plaid),
) -> dict:
    try:
        linking.remove_item(session, plaid, _item(session, item_id))
    except PlaidError as e:
        raise _plaid_http_error(e) from None
    return {"ok": True}


class AccountIn(BaseModel):
    owner: Literal["me", "husband", "joint"] | None = None
    hidden: bool | None = None


@router.post("/api/accounts/{account_id}")
def account_update(
    account_id: int,
    body: AccountIn,
    user: User = Depends(require_csrf),
    session: Session = Depends(get_session),
) -> dict:
    acct = session.get(Account, account_id)
    if acct is None:
        raise HTTPException(404, "No such account.")
    if body.owner is not None:
        acct.owner = body.owner
    if body.hidden is not None:
        acct.hidden = body.hidden
    session.commit()
    return {"owner": acct.owner, "hidden": acct.hidden}


__all__ = ["router", "LINK_KINDS"]
