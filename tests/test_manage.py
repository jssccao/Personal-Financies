from datetime import date, timedelta

import pytest

from app.models import Account, CategoryRule, PlaidItem, Setting, Transaction
from tests.conftest import ME
from tests.test_linking import as_, session


@pytest.fixture
def web(client):
    return client


def _token():
    from app.auth import csrf_token_for
    from app.config import get_settings

    return csrf_token_for(ME, get_settings())


def test_settings_page_and_save(web):
    page = web.get("/settings", headers=as_(ME))
    assert page.status_code == 200 and "Me: monthly income" in page.text and 'name="csrf_token"' in page.text
    r = web.post("/settings", headers={"Tailscale-User-Login": ME},
                 data={"csrf_token": _token(), "income_me": "$7,600", "income_husband": "6600", "home_value": "640000",
                       "mortgage_original_balance": "", "mortgage_rate": "", "mortgage_payment": "", "mortgage_balance": ""},
                 follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings?saved=1"
    feed = web.get("/api/finances", headers=as_(ME)).json()
    assert feed["monthlyIncome"] == {"me": 7600.0, "husband": 6600.0}
    assert any(a["type"] == "property" and a["balance"] == 640000.0 for a in feed["accounts"])
    # Clearing a value removes it
    web.post("/settings", headers={"Tailscale-User-Login": ME}, data={"csrf_token": _token(), "home_value": ""})
    with session() as s:
        assert s.get(Setting, "home_value") is None


def test_settings_rejects_bad_numbers_and_missing_csrf(web):
    r = web.post("/settings", headers={"Tailscale-User-Login": ME}, data={"csrf_token": _token(), "income_me": "lots"})
    assert r.status_code == 400 and "Enter a number" in r.text and 'value="lots"' in r.text
    with session() as s:
        assert s.get(Setting, "income_me") is None
    assert web.post("/settings", headers={"Tailscale-User-Login": ME}, data={"income_me": "1"}).status_code == 403


@pytest.fixture
def txns(migrated):
    today = date.today()
    with session() as s:
        item = PlaidItem(plaid_item_id="i", linked_by="me", institution_name="Bank", access_token_enc="x")
        cc = Account(plaid_account_id="a", name="Card", type="credit", owner="me")
        item.accounts = [cc]
        s.add(item)
        s.flush()
        for i, (name, amt, p, d) in enumerate([
            ("Mystery Shop", 42.0, None, None),
            ("Mystery Shop", 8.0, None, None),
            ("Blue Bottle", 6.5, "FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE"),
        ]):
            s.add(Transaction(account_id=cc.id, plaid_transaction_id=f"t{i}", date=today - timedelta(days=3), amount=amt,
                              name=name, merchant=name, pfc_primary=p, pfc_detailed=d))
        from app.cleaning import reclassify

        reclassify(s)
        s.commit()


def test_categories_page_lists_uncategorized_and_merchants(web, txns):
    page = web.get("/categories", headers=as_(ME)).text
    assert "Mystery Shop" in page and "2 left · $50.00" in page
    assert "Blue Bottle" in page and "Dining (Plaid's guess)" in page
    assert "payrange" in page  # seeded rules listed


def test_assigning_a_category_creates_a_rule(web, txns):
    r = web.post("/api/rules", json={"pattern": "mystery shop", "category": "Shopping"}, headers=as_(ME))
    assert r.json() == {"pattern": "mystery shop", "category": "Shopping", "changed": 2, "kept": 0}
    assert "Everything is categorized" in web.get("/categories", headers=as_(ME)).text
    # Changing it again replaces the rule instead of adding a second one
    web.post("/api/rules", json={"pattern": "Mystery Shop", "category": "household"}, headers=as_(ME))
    with session() as s:
        rules = s.query(CategoryRule).filter_by(pattern="mystery shop").all()
        assert [r.category for r in rules] == ["Household"]
        rule_id = rules[0].id
    r = web.post(f"/api/rules/{rule_id}/delete", headers=as_(ME))
    assert r.json()["changed"] == 2


def test_new_category_and_exclude(web, txns):
    r = web.post("/api/rules", json={"pattern": "mystery", "category": "Pets"}, headers=as_(ME)).json()
    assert r["category"] == "Pets"
    feed = web.get("/api/finances", headers=as_(ME)).json()
    assert {t["category"] for t in feed["transactions"] if t["description"] == "Mystery Shop"} == {"Pets"}
    web.post("/api/rules", json={"pattern": "blue bottle", "category": "exclude"}, headers=as_(ME))
    feed = web.get("/api/finances", headers=as_(ME)).json()
    assert not any(t["description"] == "Blue Bottle" for t in feed["transactions"])


def test_rule_validation(web, txns):
    assert web.post("/api/rules", json={"pattern": "x", "category": "Dining"}, headers=as_(ME)).status_code == 422
    assert web.post("/api/rules", json={"pattern": "abc", "category": "Uncategorized"}, headers=as_(ME)).status_code == 400
    assert web.post("/api/rules", json={"pattern": "re:([", "category": "Dining"}, headers=as_(ME)).status_code == 400
    assert web.post("/api/rules", json={"pattern": "abc", "category": "Dining"},
                    headers={"Tailscale-User-Login": ME}).status_code == 403


def test_money_format():
    from app.templating import money

    assert (money(-40), money(1234.5), money(2910, False)) == ("-$40.00", "$1,234.50", "$2,910")


def _cats(web):
    return {t["description"]: t["category"] for t in web.get("/api/finances", headers=as_(ME)).json()["transactions"]}


def test_uncategorized_shows_card_owner_and_dates(web, txns):
    with session() as s:
        acct = s.query(Account).one()
        acct.mask, acct.name = "9876", "Sapphire"
        s.commit()
    page = web.get("/categories", headers=as_(ME)).text
    assert "Sapphire ••9876 (Bank) · Me" in page  # card, institution, whose
    day = (date.today() - timedelta(days=3)).strftime("%b %-d, %Y")
    assert day in page and "“Mystery Shop”" in page and "$42.00" in page


def test_rename_category_including_plaids(web, txns):
    assert _cats(web)["Blue Bottle"] == "Dining"  # from Plaid's category
    web.post("/api/rules", json={"pattern": "mystery shop", "category": "Dining"}, headers=as_(ME))
    r = web.post("/api/categories/rename", json={"old": "Dining", "new": "Eating out"}, headers=as_(ME)).json()
    assert r["name"] == "Eating out" and not r["merged"]
    cats = _cats(web)
    assert cats["Blue Bottle"] == "Eating out" and cats["Mystery Shop"] == "Eating out"
    with session() as s:
        from app.cleaning import reclassify

        reclassify(s)  # as after a sync: the rename sticks
        s.commit()
        assert s.query(CategoryRule).filter_by(pattern="mystery shop").one().category == "Eating out"
    assert _cats(web)["Blue Bottle"] == "Eating out"
    # Renamed again: follows the chain
    web.post("/api/categories/rename", json={"old": "Eating out", "new": "Food out"}, headers=as_(ME))
    assert _cats(web)["Blue Bottle"] == "Food out"


def test_rename_into_existing_merges(web, txns):
    r = web.post("/api/categories/rename", json={"old": "Dining", "new": "groceries"}, headers=as_(ME)).json()
    assert r == {"name": "Groceries", "merged": True, "changed": 1}
    assert _cats(web)["Blue Bottle"] == "Groceries"
    from app.models import Category

    with session() as s:
        assert s.get(Category, "Dining") is None


def test_delete_category(web, txns):
    web.post("/api/rules", json={"pattern": "mystery shop", "category": "Dining"}, headers=as_(ME))
    r = web.post("/api/categories/delete", json={"name": "Dining"}, headers=as_(ME)).json()
    assert r["deleted"] == "Dining" and r["rules_removed"] == 1
    cats = _cats(web)
    assert cats["Blue Bottle"] == "Uncategorized" and cats["Mystery Shop"] == "Uncategorized"
    page = web.get("/categories", headers=as_(ME)).text
    assert "Blue Bottle" in page.split("Change a merchant")[0]  # back under "Needs a category"
    # Creating "Dining" again by hand brings Plaid's Dining back too
    web.post("/api/rules", json={"pattern": "mystery shop", "category": "Dining"}, headers=as_(ME))
    assert _cats(web) == {"Blue Bottle": "Dining", "Mystery Shop": "Dining"}


def test_category_edit_validation(web, txns):
    h = as_(ME)
    assert web.post("/api/categories/rename", json={"old": "Nope", "new": "X"}, headers=h).status_code == 400
    assert web.post("/api/categories/rename", json={"old": "Dining", "new": "Exclude"}, headers=h).status_code == 400
    assert web.post("/api/categories/rename", json={"old": "Dining", "new": "uncategorized"}, headers=h).status_code == 400
    assert web.post("/api/categories/delete", json={"name": "Nope"}, headers=h).status_code == 400
    assert web.post("/api/categories/delete", json={"name": "Dining"},
                    headers={"Tailscale-User-Login": ME}).status_code == 403
    page = web.get("/categories", headers=h).text
    assert 'data-rename="Dining"' in page and 'data-delcat="Dining"' in page


def test_needs_a_category_date_filter(web, migrated):
    from app.cleaning import reclassify

    today = date.today()
    with session() as s:
        item = PlaidItem(plaid_item_id="i2", linked_by="me", institution_name="Bank", access_token_enc="x")
        cc = Account(plaid_account_id="a2", name="Card", type="credit", owner="me")
        item.accounts = [cc]
        s.add(item)
        s.flush()
        for i, (name, d) in enumerate([("Recent Shop", today), ("Last Year Shop", date(today.year - 1, 6, 15))]):
            s.add(Transaction(account_id=cc.id, plaid_transaction_id=f"d{i}", date=d, amount=10.0, name=name, merchant=name))
        reclassify(s)
        s.commit()

    def needs(since=None):
        page = web.get("/categories" + (f"?since={since}" if since else ""), headers=as_(ME)).text
        return page.split("Change a merchant")[0]

    ytd = needs()  # year to date by default
    assert "Recent Shop" in ytd and "Last Year Shop" not in ytd
    assert "1 more merchant only has transactions outside this period" in ytd
    all3 = needs("3y")
    assert "Recent Shop" in all3 and "Last Year Shop" in all3 and "outside this period" not in all3
    assert 'value="3y" selected' in all3
    assert "Recent Shop" in needs("30d")
    assert "Recent Shop" in needs("bogus")  # unknown value falls back to year to date
    # Categorizing from a filtered view applies to all dates
    web.post("/api/rules", json={"pattern": "last year shop", "category": "Shopping"}, headers=as_(ME))
    assert "Last Year Shop" not in needs("3y")


def _tx_ids(name):
    with session() as s:
        return [t.id for t in s.query(Transaction).filter_by(name=name).order_by(Transaction.amount.desc())]


def _feed(web):
    return [(t["description"], t["amount"], t["category"]) for t in web.get("/api/finances", headers=as_(ME)).json()["transactions"]]


def test_categorize_one_transaction(web, txns):
    big, small = _tx_ids("Mystery Shop")  # 42.00 and 8.00
    r = web.post(f"/api/transactions/{big}/category", json={"category": "Household"}, headers=as_(ME)).json()
    assert r == {"category": "Household", "excluded": False, "manual": "Household"}
    assert ("Mystery Shop", 42.0, "Household") in _feed(web) and ("Mystery Shop", 8.0, "Uncategorized") in _feed(web)
    # The merchant still needs a category for its other transaction
    needs = web.get("/categories?since=3y", headers=as_(ME)).text.split("Find a transaction")[0]
    assert "Mystery Shop" in needs and "1 left · $8.00" in needs and f'data-tx="{small}"' in needs
    # ...and the one already done stays listed, marked, with Undo instead of a menu
    assert "✓ 1 done" in needs and "✓ Household · set by hand" in needs and f'data-undo="{big}"' in needs
    assert f'data-tx="{big}"' not in needs
    # A merchant rule doesn't override the one set by hand...
    web.post("/api/rules", json={"pattern": "mystery shop", "category": "Shopping"}, headers=as_(ME))
    assert ("Mystery Shop", 42.0, "Household") in _feed(web) and ("Mystery Shop", 8.0, "Shopping") in _feed(web)
    # ...and neither does a re-run of the cleaning (as after a sync)
    from app.cleaning import reclassify

    with session() as s:
        reclassify(s)
        s.commit()
    assert ("Mystery Shop", 42.0, "Household") in _feed(web)
    # Back to automatic: follows the rule again
    r = web.post(f"/api/transactions/{big}/category", json={"category": None}, headers=as_(ME)).json()
    assert r["manual"] is None and r["category"] == "Shopping"


def test_exclude_one_transaction_and_new_category(web, txns):
    big, small = _tx_ids("Mystery Shop")
    web.post(f"/api/transactions/{big}/category", json={"category": "exclude"}, headers=as_(ME))
    assert [x for x in _feed(web) if x[0] == "Mystery Shop"] == [("Mystery Shop", 8.0, "Uncategorized")]
    r = web.post(f"/api/transactions/{small}/category", json={"category": "Gifts"}, headers=as_(ME)).json()
    assert r["category"] == "Gifts"
    assert "data-rename=\"Gifts\"" in web.get("/categories", headers=as_(ME)).text  # new category exists


def test_one_off_categories_follow_renames_and_deletes(web, txns):
    big, _ = _tx_ids("Mystery Shop")
    web.post(f"/api/transactions/{big}/category", json={"category": "Household"}, headers=as_(ME))
    web.post("/api/categories/rename", json={"old": "Household", "new": "Home"}, headers=as_(ME))
    assert ("Mystery Shop", 42.0, "Home") in _feed(web)
    web.post("/api/categories/delete", json={"name": "Home"}, headers=as_(ME))
    assert ("Mystery Shop", 42.0, "Uncategorized") in _feed(web)
    with session() as s:
        assert s.get(Transaction, big).manual_category is None


def test_find_a_transaction(web, txns):
    def found(q):
        return web.get(f"/categories?q={q}", headers=as_(ME)).text.split("Find a transaction")[1].split("Change a merchant")[0]

    page = found("mystery")
    assert page.count("Mystery Shop</b>") == 2 and "Now: Uncategorized" in page
    page = found("6.50")
    assert "Blue Bottle</b>" in page and "Mystery Shop</b>" not in page and "Plaid's guess" in page
    assert "No transactions match" in web.get("/categories?q=zzz", headers=as_(ME)).text


def test_one_off_category_validation(web, txns):
    big, _ = _tx_ids("Mystery Shop")
    assert web.post("/api/transactions/99999/category", json={"category": "Dining"}, headers=as_(ME)).status_code == 404
    assert web.post(f"/api/transactions/{big}/category", json={"category": "Uncategorized"},
                    headers=as_(ME)).status_code == 400
    assert web.post(f"/api/transactions/{big}/category", json={"category": "Dining"},
                    headers={"Tailscale-User-Login": ME}).status_code == 403


def test_set_by_hand_list_and_find_marks(web, txns):
    big, small = _tx_ids("Mystery Shop")
    page = web.get("/categories", headers=as_(ME)).text
    assert "Nothing yet." in page.split("Find a transaction")[0]
    web.post(f"/api/transactions/{small}/category", json={"category": "Household"}, headers=as_(ME))
    web.post(f"/api/transactions/{big}/category", json={"category": "Exclude"}, headers=as_(ME))
    page = web.get("/categories?q=mystery", headers=as_(ME)).text
    by_hand = page.split('id="byhand"')[1].split('id="find"')[0]
    # Most recently changed first; Exclude shown as "Not spending"
    assert by_hand.index(f'data-row="{big}"') < by_hand.index(f'data-row="{small}"')
    assert "✓ Not spending · set by hand" in by_hand and "✓ Household · set by hand" in by_hand
    # Every Mystery Shop transaction is handled, so the merchant no longer needs a category
    assert "Mystery Shop" not in page.split('id="byhand"')[0]
    found = page.split('id="find"')[1].split("Change a merchant")[0]
    assert found.count("isdone") == 2 and found.count("set by hand") == 2
    # Undo puts it back
    web.post(f"/api/transactions/{small}/category", json={"category": None}, headers=as_(ME))
    with session() as s:
        t = s.get(Transaction, small)
        assert t.manual_category is None and t.manual_set_at is None
    assert f'data-row="{small}"' not in web.get("/categories", headers=as_(ME)).text.split('id="byhand"')[1].split('id="find"')[0]


def test_category_menus_are_alphabetical(web, txns):
    web.post("/api/rules", json={"pattern": "mystery shop", "category": "aardvark care"}, headers=as_(ME))
    page = web.get("/categories", headers=as_(ME)).text
    menu = page.split('id="nc"')[1].split("</select>")[0]  # the Rules section's category menu
    import re

    names = re.findall(r"<option>([^<]+)</option>", menu)
    assert names == sorted(names, key=str.casefold) and names[0] == "aardvark care"
    assert 'value="Exclude">Exclude' in menu  # Exclude stays at the end
    listed = re.findall(r'data-rename="([^"]+)"', page)
    assert listed == sorted(listed, key=str.casefold)


@pytest.fixture
def costco(migrated):
    from app.cleaning import reclassify

    today = date.today()
    with session() as s:
        item = PlaidItem(plaid_item_id="i3", linked_by="me", institution_name="Bank", access_token_enc="x")
        cc = Account(plaid_account_id="a3", name="Card", type="credit", owner="me")
        item.accounts = [cc]
        s.add(item)
        s.flush()
        for i, (name, d, amt) in enumerate([("Costco Whse", today, 200.0), ("Costco Whse", date(today.year - 1, 3, 2), 150.0),
                                            ("Costco Gas", today, 60.0), ("Blue Bottle", today, 6.0)]):
            s.add(Transaction(account_id=cc.id, plaid_transaction_id=f"c{i}", date=d, amount=amt, name=name.upper(),
                              merchant=name, pfc_primary="GENERAL_MERCHANDISE", pfc_detailed="GENERAL_MERCHANDISE_SUPERSTORES"))
        reclassify(s)
        s.commit()


def test_search_merchants(web, costco):
    page = web.get("/categories?m=costco", headers=as_(ME)).text.split('id="merchants"')[1]
    assert "<b>Costco Whse</b>" in page and "<b>Costco Gas</b>" in page and "Blue Bottle" not in page
    assert "2× · $350.00" in page and "Now: Groceries" in page  # all dates, seeded costco rule
    assert "No merchants match" in web.get("/categories?m=zzz", headers=as_(ME)).text


def test_merchant_choice_beats_broader_rules(web, costco):
    with session() as s:
        whse_ids = [t.id for t in s.query(Transaction).filter_by(merchant="Costco Whse")]
    web.post(f"/api/transactions/{whse_ids[0]}/category", json={"category": "Gifts"}, headers=as_(ME))
    # The seeded 'costco' rule has priority 100; choosing for one merchant still wins
    r = web.post("/api/rules", json={"pattern": "costco whse", "category": "Household", "merchant": True},
                 headers=as_(ME)).json()
    assert r["kept"] == 1
    cats = {(t["description"], t["amount"]): t["category"]
            for t in web.get("/api/finances", headers=as_(ME)).json()["transactions"]}
    assert cats[("Costco Whse", 150.0)] == "Household"  # older one changed too
    assert cats[("Costco Whse", 200.0)] == "Gifts"  # set by hand: kept
    assert cats[("Costco Gas", 60.0)] == "Groceries"  # other merchants untouched
    with session() as s:
        assert s.query(CategoryRule).filter_by(pattern="costco whse").one().priority == 101
