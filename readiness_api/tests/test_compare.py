import pytest
"""Fixed catalog prices: online when same or cheaper, otherwise first vendor to accept. Catalog delete."""
from app.llm import AnthropicClient
from tests.test_flow import VILLA, checklist, full_inspection


class FakeClaude(AnthropicClient):
    """Kettle catalog price is 35: Amazon has it for 28. Iron (catalog 35) is dearer online."""
    calls = 0

    def __init__(self):
        pass

    def search_json(self, system, user, domains, max_uses=10, location_country=None):
        FakeClaude.calls += 1
        assert "amazon.ca" in domains
        return {"items": [
            {"name": "Electric kettle (1.7 L)", "store": "Amazon", "title": "1.5L kettle", "price": 28, "url": "https://www.amazon.ca/dp/X"},
            {"name": "Iron", "store": "Walmart", "price": 50, "url": "https://www.walmart.ca/p/Y"},
            {"name": "Nonsense", "price": 0}]}


@pytest.fixture
def first_accept(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "pricing_mode", "first_accept")


def fake_ai(monkeypatch):
    import app.services.compare as cm
    FakeClaude.calls = 0
    monkeypatch.setattr(cm, "get_llm", lambda: FakeClaude())


def setup(client, vendors=("Goa Home Supplies", "Panjim Traders"), include_other_city=True):
    pid = client.post("/properties", json=VILLA).json()["id"]
    for i, name in enumerate(vendors):
        client.post("/vendors", json={"name": name, "email": f"v{i}@example.com", "cities": ["Toronto"]})
    if include_other_city:
        client.post("/vendors", json={"name": "Mumbai Mart", "email": "c@example.com", "cities": ["Vancouver"]})  # other city
    cl = checklist(client, pid)
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True,
               "items": full_inspection(cl, kettle=(0, 0), iron=(0, 0))})
    return pid


def by_vendor(client, pid):
    return {p["vendor_name"]: p for p in client.get("/purchase-requests", params={"property_id": pid}).json()}


def token(pr):
    return pr["vendor_link"].rsplit("/", 1)[1]


def findings(client, pid):
    return {f["name"]: f["status"] for f in client.get(f"/properties/{pid}/findings").json()}


def test_online_when_cheaper_rest_to_vendors_first_to_accept(client, sent, monkeypatch, first_accept):
    fake_ai(monkeypatch)
    pid = setup(client)
    prs = list(by_vendor(client, pid).values())
    assert len(prs) == 2 and len({p["group_id"] for p in prs}) == 1          # Mumbai Mart not asked
    assert all(p["status"] == "pending_approval" for p in prs) and not sent

    # one approval: kettle cheaper online -> buy online; iron -> vendors at catalog price
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    assert FakeClaude.calls == 1
    prs = by_vendor(client, pid)
    online = prs["Online stores"]
    assert online["buy_online"] and online["status"] == "approved"
    assert [l["name"] for l in online["lines"]] == ["Electric kettle (1.7 L)"]
    assert online["lines"][0]["buy_url"] == "https://www.amazon.ca/dp/X" and online["quoted_total"] == 28
    for v in ("Goa Home Supplies", "Panjim Traders"):
        assert prs[v]["status"] == "sent" and [l["name"] for l in prs[v]["lines"]] == ["Iron"]
    assert len(sent) == 2 and "35" in sent[0][3] and "fixed prices" in sent[0][3]

    # vendor page: fixed price, no price entry
    view = client.get(f"/vendor/r/{token(prs['Panjim Traders'])}/data").json()
    assert view["can_accept"] and view["lines"][0]["unit_price"] == 35
    # online request has no vendor page
    assert client.get(f"/vendor/r/{token(online)}/data").status_code == 404

    # Panjim accepts first -> confirmed; Goa's request closes and Goa is told
    line = prs["Panjim Traders"]["lines"][0]["id"]
    view = client.post(f"/vendor/r/{token(prs['Panjim Traders'])}/accept", json={"line_ids": [line], "eta": "2026-12-10"}).json()
    assert view["status"] == "quote_review" and view["quoted_total"] == 35
    client.post(f"/purchase-requests/{prs['Panjim Traders']['id']}/approve", json={})
    goa = client.get(f"/purchase-requests/{prs['Goa Home Supplies']['id']}").json()
    assert goa["status"] == "cancelled" and goa["lines"][0]["note"] == "Supplied by another vendor"
    assert any(m[1] == "v0@example.com" and "already been supplied" in m[3] for m in sent)
    # Goa is too late
    late = client.post(f"/vendor/r/{token(goa)}/accept", json={"line_ids": [goa["lines"][0]["id"]]})
    assert late.status_code in (404, 409)

    # team buys the kettle online
    assert findings(client, pid) == {"Electric kettle (1.7 L)": "requested", "Iron": "ordered"}
    out = client.post(f"/purchase-requests/{online['id']}/bought", json={"order_id": "403-123"}).json()
    assert out["status"] == "confirmed" and out["external_order_id"] == "403-123"
    assert findings(client, pid) == {"Electric kettle (1.7 L)": "ordered", "Iron": "ordered"}

    plan = client.get(f"/purchase-requests/{online['id']}/plan").json()
    rows = {r["name"]: r for r in plan["rows"]}
    assert rows["Electric kettle (1.7 L)"]["source"] == "Amazon (online)" and rows["Electric kettle (1.7 L)"]["state"] == "bought"
    assert rows["Iron"]["source"] == "Panjim Traders" and rows["Iron"]["state"] == "ordered"
    assert plan["online_saving"] == 7


def test_partial_accept_and_decline_reopens(client, sent, first_accept):
    pid = setup(client)        # no AI key: nothing checked online, everything to vendors
    prs = list(by_vendor(client, pid).values())
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    prs = by_vendor(client, pid)
    assert "Online stores" not in prs
    goa, pan = prs["Goa Home Supplies"], prs["Panjim Traders"]
    kettle = {l["name"]: l["id"] for l in goa["lines"]}["Electric kettle (1.7 L)"]
    # Goa takes the kettle only, then the team confirms
    client.post(f"/vendor/r/{token(goa)}/accept", json={"line_ids": [kettle]})
    assert findings(client, pid) == {"Electric kettle (1.7 L)": "requested", "Iron": "requested"}
    client.post(f"/purchase-requests/{goa['id']}/approve", json={})
    assert findings(client, pid) == {"Electric kettle (1.7 L)": "ordered", "Iron": "requested"}  # Panjim may still take the iron
    view = client.get(f"/vendor/r/{token(pan)}/data").json()
    assert [l["name"] for l in view["lines"] if l["available"] is None] == ["Iron"]
    # Panjim can't supply anything -> iron goes back on the list
    view = client.post(f"/vendor/r/{token(pan)}/accept", json={"line_ids": []}).json()
    assert view["status"] == "cancelled"
    assert findings(client, pid) == {"Electric kettle (1.7 L)": "ordered", "Iron": "open"}


def test_best_price_comparison_includes_matching_vendors_from_all_cities(client, sent):
    """Best-price comparison lists category-matching vendors beyond the property city."""
    pid = setup(client)
    prs = client.get("/purchase-requests", params={"property_id": pid}).json()
    names = {p["vendor_name"] for p in prs}
    assert names == {"Goa Home Supplies", "Panjim Traders", "Mumbai Mart"}
    assert len({p["group_id"] for p in prs}) == 1

    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    plan = client.get(f"/purchase-requests/{prs[0]['id']}/plan").json()
    assert {v["vendor"] for v in plan["vendor_columns"]} == names
    assert all(
        any(o["request_id"] == v["request_id"] for item in plan["offers"] for o in item["offers"])
        for v in plan["vendor_columns"]
    )


def test_best_price_lists_active_vendors_across_cities_even_when_category_labels_differ(client, sent):
    """Best-price mode must expose all active suppliers for manual item selection."""
    pid = client.post("/properties", json=VILLA).json()["id"]
    response = client.post(
        "/vendors",
        json={
            "name": "All-city General Vendor",
            "email": "general@example.com",
            "cities": ["Delhi"],
            "categories": ["General supplies"],
            "active": True,
        },
    )
    assert response.status_code == 201, response.text

    cl = checklist(client, pid)
    inspected = client.post(
        f"/properties/{pid}/inspections",
        json={
            "inspector_name": "A",
            "submit": True,
            "items": full_inspection(cl, kettle=(0, 0), iron=(0, 0)),
        },
    )
    assert inspected.status_code in (200, 201), inspected.text

    prs = client.get("/purchase-requests", params={"property_id": pid}).json()
    assert len(prs) == 1
    assert prs[0]["vendor_name"] == "All-city General Vendor"


def test_no_vendor_plan_requires_approval_then_source_selection(client, sent, monkeypatch):
    fake_ai(monkeypatch)
    pid = setup(client, vendors=(), include_other_city=False)
    prs = client.get("/purchase-requests", params={"property_id": pid}).json()
    assert len(prs) == 1
    draft = prs[0]
    assert not draft["buy_online"]
    assert draft["pricing"] == "best_price"
    assert draft["status"] == "pending_approval"

    # Approval checks prices, but does not create a Buy online order.
    approved = client.post(f"/purchase-requests/{draft['id']}/approve", json={}).json()
    assert approved["status"] == "approved" and not approved["buy_online"]

    plan = client.get(f"/purchase-requests/{draft['id']}/plan").json()
    assert plan["mode"] == "best_price" and plan["deciding"]
    assert plan["vendor_columns"] == []
    kettle = next(o for o in plan["offers"] if o["name"] == "Electric kettle (1.7 L)")
    assert any(x["store"] == "Amazon" and x["price"] == 28 for x in kettle["online_all"])

    # The online purchase card appears only after a marketplace is selected.
    iron = next(o for o in plan["offers"] if o["name"] == "Iron")
    decided = client.post(
        f"/purchase-requests/{draft['id']}/decide",
        json={"choices": {kettle["key"]: "online:Amazon", iron["key"]: "none"}},
    )
    assert decided.status_code == 200, decided.text
    after = client.get("/purchase-requests", params={"property_id": pid}).json()
    online = next(p for p in after if p["buy_online"])
    assert online["status"] == "approved"
    assert [line["name"] for line in online["lines"]] == ["Electric kettle (1.7 L)"]
    assert findings(client, pid)["Electric kettle (1.7 L)"] == "requested"


def test_no_vendor_without_online_matches_does_not_create_buy_online_order(client, sent, monkeypatch):
    """No marketplace match must leave the approved plan available for a manual decision."""
    import app.services.compare as cm

    class NoMatches(AnthropicClient):
        def __init__(self):
            pass

        def search_json(self, system, user, domains, max_uses=10, location_country=None):
            return {"items": []}

    monkeypatch.setattr(cm, "get_llm", lambda: NoMatches())
    pid = setup(client, vendors=(), include_other_city=False)
    before = client.get("/purchase-requests", params={"property_id": pid}).json()
    assert len(before) == 1 and not before[0]["buy_online"]

    out = client.post(f"/purchase-requests/{before[0]['id']}/approve", json={}).json()
    assert out["status"] == "approved" and not out["buy_online"]
    plan = client.get(f"/purchase-requests/{before[0]['id']}/plan").json()
    assert plan["deciding"] and plan["vendor_columns"] == []
    assert all(not offer["online_all"] for offer in plan["offers"])
    assert set(findings(client, pid).values()) == {"requested"}

    again = client.post(f"/properties/{pid}/purchase-requests/auto").json()
    assert again["created"] == []
    assert len(client.get("/purchase-requests", params={"property_id": pid}).json()) == 1


def test_team_declines_acceptance_items_go_back_to_other_vendor(client, sent, first_accept):
    pid = setup(client)
    prs = list(by_vendor(client, pid).values())
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    prs = by_vendor(client, pid)
    goa, pan = prs["Goa Home Supplies"], prs["Panjim Traders"]
    client.post(f"/vendor/r/{token(goa)}/accept", json={"line_ids": [l["id"] for l in goa["lines"]],
                                                         "prices": {str(goa["lines"][0]["id"]): 90}})
    assert all(l["available"] is False for l in client.get(f"/vendor/r/{token(pan)}/data").json()["lines"])
    client.post(f"/purchase-requests/{goa['id']}/reject", json={"reason": "too expensive"})
    view = client.get(f"/vendor/r/{token(pan)}/data").json()
    assert view["can_accept"] and all(l["available"] is None for l in view["lines"])
    assert set(findings(client, pid).values()) == {"requested"}


def test_typed_catalog_name_gets_catalog_price(client):
    pid = client.post("/properties", json=VILLA).json()["id"]
    cl = checklist(client, pid)
    items = full_inspection(cl) + [{"name": "electric kettle", "condition": "missing", "needed_qty": 1}]
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True, "items": items})
    f = client.get(f"/properties/{pid}/findings").json()
    assert len(f) == 1 and f[0]["unit_price_estimate"] == 35 and f[0]["category"] == "Kitchen"


def test_reject_rejects_whole_plan(client, sent):
    pid = setup(client)
    prs = client.get("/purchase-requests", params={"property_id": pid}).json()
    client.post(f"/purchase-requests/{prs[0]['id']}/reject", json={"reason": "not now"})
    assert {p["status"] for p in client.get("/purchase-requests", params={"property_id": pid}).json()} == {"rejected"}
    assert set(findings(client, pid).values()) == {"open"}


def test_catalog_delete(client):
    new = client.post("/catalog", json={"key": "door_mat", "name": "Door mat", "category": "General",
                                         "unit_price_estimate": 300}).json()
    assert client.delete(f"/catalog/{new['id']}").status_code == 204
    assert all(i["key"] != "door_mat" for i in client.get("/catalog?include_inactive=true").json())   # really gone
    # used item: hidden, key freed
    pid = client.post("/properties", json=VILLA).json()["id"]
    cl = checklist(client, pid)
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True, "items": full_inspection(cl, kettle=(0, 0))})
    kid = cl["kettle"]["catalog_item_id"]
    assert client.delete(f"/catalog/{kid}").status_code == 204
    assert all(i["id"] != kid for i in client.get("/catalog").json())
    assert "kettle" not in checklist(client, pid)
    assert client.post("/catalog", json={"key": "kettle", "name": "Kettle", "category": "Kitchen",
                                         "unit_price_estimate": 1000}).status_code == 201


# ---------------------------------------------------------------- best price (default)

def test_best_price_vendor_vs_online(client, sent, monkeypatch):
    """Kettle: catalog 35, Amazon 28, Goa 27 -> Goa. Iron: catalog 35, Walmart 50, Panjim 33,
    Goa can't -> Panjim. Unpicked/no-reply vendors are told."""
    fake_ai(monkeypatch)
    pid = setup(client, vendors=("Goa Home Supplies", "Panjim Traders", "Mapusa Mart"))
    prs = list(by_vendor(client, pid).values())
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    prs = by_vendor(client, pid)
    assert "Online stores" not in prs                    # nothing decided yet
    goa, pan = prs["Goa Home Supplies"], prs["Panjim Traders"]
    assert goa["status"] == "sent" and goa["reply_by"] and len(goa["lines"]) == 2
    assert "best price gets the order" in sent[0][3]
    ids = lambda pr: {l["name"]: l["id"] for l in pr["lines"]}
    v = client.post(f"/vendor/r/{token(goa)}/accept", json={"line_ids": [ids(goa)["Electric kettle (1.7 L)"]],
                    "prices": {str(ids(goa)["Electric kettle (1.7 L)"]): 27}}).json()
    assert v["status"] == "quote_review"
    client.post(f"/vendor/r/{token(pan)}/accept", json={"line_ids": list(ids(pan).values()),
                "prices": {str(ids(pan)["Iron"]): 33}})
    # Panjim's kettle at catalog 35 doesn't take it from Goa: nothing is taken before the decision
    plan = client.get(f"/purchase-requests/{goa['id']}/plan").json()
    assert plan["mode"] == "best_price" and plan["deciding"] and not plan["ready"]      # Mapusa hasn't replied
    rec = {o["name"]: o for o in plan["offers"]}
    assert rec["Electric kettle (1.7 L)"]["recommended"] == str(goa["id"])
    assert rec["Iron"]["recommended"] == str(pan["id"])

    # override: buy the kettle on Amazon instead
    client.post(f"/purchase-requests/{goa['id']}/decide", json={"choices": {rec["Electric kettle (1.7 L)"]["key"]: "online"}})
    prs = by_vendor(client, pid)
    assert prs["Panjim Traders"]["status"] == "confirmed" and prs["Panjim Traders"]["quoted_total"] == 33
    assert prs["Goa Home Supplies"]["status"] == "cancelled" and prs["Mapusa Mart"]["status"] == "cancelled"
    online = prs["Online stores"]
    assert online["status"] == "approved" and online["quoted_total"] == 28
    subjects = [m[2] for m in sent]
    assert any("not selected" in x for x in subjects) and any("closed" in x for x in subjects)
    assert any(x.startswith("Order confirmed") for x in subjects)
    assert set(findings(client, pid).values()) == {"requested", "ordered"}
    # deciding twice is refused
    assert client.post(f"/purchase-requests/{goa['id']}/decide", json={}).status_code == 409


def test_best_price_default_choice_and_nothing_cheap(client, sent):
    pid = setup(client)        # no AI: no online prices
    prs = list(by_vendor(client, pid).values())
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    prs = by_vendor(client, pid)
    goa, pan = prs["Goa Home Supplies"], prs["Panjim Traders"]
    ids = {l["name"]: l["id"] for l in goa["lines"]}
    client.post(f"/vendor/r/{token(goa)}/accept", json={"line_ids": list(ids.values()),
                "prices": {str(ids["Iron"]): 60}})          # iron above catalog
    client.post(f"/vendor/r/{token(pan)}/accept", json={"line_ids": []})  # can't supply
    mumbai = prs["Mumbai Mart"]
    client.post(f"/vendor/r/{token(mumbai)}/accept", json={"line_ids": []})  # other-city vendor can't supply
    plan = client.get(f"/purchase-requests/{goa['id']}/plan").json()
    assert plan["ready"]                                                  # everyone replied
    iron = next(o for o in plan["offers"] if o["name"] == "Iron")
    assert iron["over_catalog"] and iron["recommended"] == str(goa["id"])
    # team says no to the expensive iron
    client.post(f"/purchase-requests/{goa['id']}/decide", json={"choices": {iron["key"]: "none"}})
    assert findings(client, pid) == {"Electric kettle (1.7 L)": "ordered", "Iron": "open"}
    goa = client.get(f"/purchase-requests/{goa['id']}").json()
    assert goa["status"] == "confirmed" and goa["quoted_total"] == 35


class BothStores(FakeClaude):
    """The same kettle on Amazon and Walmart (twice on Walmart: the cheaper listing is kept)."""

    def search_json(self, system, user, domains, max_uses=10, location_country=None):
        assert "walmart.ca" in domains and "EVERY site" in system
        return {"items": [
            {"name": "Electric kettle (1.7 L)", "store": "Amazon.ca", "price": 28, "url": "https://www.amazon.ca/dp/X"},
            {"name": "Electric kettle (1.7 L)", "store": "walmart", "price": 31, "url": "https://www.walmart.ca/p/A"},
            {"name": "Electric kettle (1.7 L)", "store": "Walmart", "price": 27, "url": "https://www.walmart.ca/p/B"}]}


def test_online_prices_from_every_store(client, sent, monkeypatch, first_accept):
    import app.services.compare as cm
    monkeypatch.setattr(cm, "get_llm", lambda: BothStores())
    pid = setup(client)
    pr = next(iter(by_vendor(client, pid).values()))
    plan = client.post(f"/purchase-requests/{pr['id']}/online-prices").json()
    kettle = next(r for r in plan["rows"] if r["name"] == "Electric kettle (1.7 L)")
    assert [(x["store"], x["price"]) for x in kettle["online_all"]] == [("Walmart", 27), ("Amazon", 28)]
    assert kettle["online"]["store"] == "Walmart" and kettle["cheaper_online"]


def test_catalog_search_name_is_sent_to_the_online_check(client, sent, monkeypatch, first_accept):
    import app.services.compare as cm
    seen = []

    class Spy(FakeClaude):
        def search_json(self, system, user, domains, max_uses=10, location_country=None):
            seen.append(user)
            return {"items": []}

    monkeypatch.setattr(cm, "get_llm", lambda: Spy())
    kettle = next(i for i in client.get("/catalog").json() if i["name"] == "Electric kettle (1.7 L)")
    assert kettle["search_name"] is None
    r = client.patch(f"/catalog/{kettle['id']}", json={"search_name": "Prestige PKOSS 1.5L kettle"})
    assert r.json()["search_name"] == "Prestige PKOSS 1.5L kettle"
    pid = setup(client)
    pr = next(iter(by_vendor(client, pid).values()))
    client.post(f"/purchase-requests/{pr['id']}/online-prices")
    assert '"search_for": "Prestige PKOSS 1.5L kettle"' in seen[0]
    assert seen[0].count("search_for") == 1                     # only items that have one


def test_online_price_search_splits_batch_when_ai_response_is_truncated(client, monkeypatch, first_accept):
    """A truncated multi-item response is retried as smaller product batches."""
    import json
    import app.services.compare as cm

    class TruncatingClaude(AnthropicClient):
        calls = []

        def __init__(self):
            pass

        def search_json(self, system, user, domains, max_uses=10, location_country=None):
            payload = json.loads(user.split("Items:\n", 1)[1])
            self.calls.append([item["name"] for item in payload])
            if len(payload) > 1:
                raise ValueError("The online search response was truncated because output was too large")
            item = payload[0]
            site = domains[0]
            return {"items": [{
                "name": item["name"], "store": "Amazon", "title": item["name"],
                "price": 25, "url": f"https://{site}/dp/TEST", "in_stock": True,
            }]}

    monkeypatch.setattr(cm, "get_llm", lambda: TruncatingClaude())
    TruncatingClaude.calls = []
    pid = setup(client)
    pr = next(iter(by_vendor(client, pid).values()))
    response = client.post(f"/purchase-requests/{pr['id']}/online-prices")
    assert response.status_code == 200
    assert len(TruncatingClaude.calls) >= 3
    assert all(len(batch) == 1 for batch in TruncatingClaude.calls[1:])
    assert len(response.json()["rows"]) >= 2
