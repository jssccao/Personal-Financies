"""An in-memory stand-in for Plaid's API, served through httpx.MockTransport."""

import itertools
import json

import httpx

ACCOUNTS = [
    {"account_id": "chk", "name": "Plaid Checking", "official_name": None, "mask": "0000", "type": "depository",
     "subtype": "checking", "balances": {"current": 110.0, "available": 100.0, "iso_currency_code": "USD"}},
    {"account_id": "cc", "name": "Plaid Credit Card", "official_name": None, "mask": "3333", "type": "credit",
     "subtype": "credit card", "balances": {"current": 410.0, "available": None, "iso_currency_code": "USD"}},
]


class FakePlaid:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.items: dict[str, dict] = {}  # access_token -> item
        self.fail_next: list[tuple[int, dict]] = []  # queued error responses
        self._n = itertools.count(1)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def error(self, status, code, error_type="ITEM_ERROR", message="error"):
        return status, {"error_type": error_type, "error_code": code, "error_message": message, "request_id": "req"}

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body.pop("client_id") == "test-client" and body.pop("secret") == "test-secret"
        self.calls.append((request.url.path, body))
        if self.fail_next:
            status, data = self.fail_next.pop(0)
            return httpx.Response(status, json=data)
        status, data = self.route(request.url.path, body)
        return httpx.Response(status, json=data)

    def route(self, path, body):
        n = next(self._n)
        if path == "/link/token/create":
            return 200, {"link_token": f"link-sandbox-{n:08d}-aaaa"}
        if path == "/item/public_token/exchange":
            inst = body["public_token"].split(":")[1]  # tests use "public-sandbox-x:<institution>"
            token = f"access-sandbox-{n:08d}-bbbb-cccc"
            self.items[token] = {"item_id": f"item-{n}", "institution_id": inst, "login_required": False,
                                 "accounts": [dict(a, account_id=f"{a['account_id']}-{n}") for a in ACCOUNTS]}
            return 200, {"access_token": token, "item_id": f"item-{n}"}
        item = self.items.get(body.get("access_token", ""))
        if path == "/institutions/get_by_id":
            return 200, {"institution": {"institution_id": body["institution_id"], "name": f"Bank {body['institution_id']}"}}
        if item is None:
            return self.error(400, "INVALID_ACCESS_TOKEN", "INVALID_INPUT", f"bad token {body.get('access_token')}")
        if item["login_required"]:
            return self.error(400, "ITEM_LOGIN_REQUIRED", message="the login details of this item have changed")
        if path == "/item/get":
            return 200, {"item": {"item_id": item["item_id"], "institution_id": item["institution_id"]}}
        if path == "/accounts/get":
            return 200, {"accounts": item["accounts"]}
        if path == "/transactions/sync":
            pages = item.setdefault("sync_pages", [])
            i = int(body.get("cursor") or 0)
            if item.get("mutate_once"):
                item["mutate_once"] = False
                return self.error(400, "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION", "TRANSACTIONS_ERROR")
            if item.get("no_transactions"):
                return self.error(400, "PRODUCTS_NOT_SUPPORTED", "ITEM_ERROR")
            if i >= len(pages):
                return 200, {"added": [], "modified": [], "removed": [], "next_cursor": str(i), "has_more": False}
            page = pages[i]
            return 200, {"added": page.get("added", []), "modified": page.get("modified", []),
                         "removed": page.get("removed", []), "next_cursor": str(i + 1), "has_more": i + 1 < len(pages)}
        if path == "/liabilities/get":
            if item.get("no_liabilities"):
                return self.error(400, "PRODUCTS_NOT_SUPPORTED", "ITEM_ERROR")
            return 200, {"liabilities": item.get("liabilities", {"credit": [], "mortgage": [], "student": []})}
        if path == "/investments/holdings/get":
            return 200, item.get("holdings", {"holdings": [], "securities": []})
        if path == "/item/remove":
            del self.items[body["access_token"]]
            return 200, {}
        return 404, {}


def txn(tid, account_id, amount, name, date="2026-10-14", merchant=None, primary=None, detailed=None, pending=False):
    return {"transaction_id": tid, "account_id": account_id, "amount": amount, "name": name, "merchant_name": merchant,
            "date": date, "authorized_date": None, "iso_currency_code": "USD", "pending": pending,
            "payment_channel": "online",
            "personal_finance_category": {"primary": primary, "detailed": detailed} if primary else None}
