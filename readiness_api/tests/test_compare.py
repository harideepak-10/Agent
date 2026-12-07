import pytest
"""Fixed catalog prices: online when same or cheaper, otherwise first vendor to accept. Catalog delete."""
from app.llm import AnthropicClient
from tests.test_flow import VILLA, checklist, full_inspection


class FakeClaude(AnthropicClient):
    """Kettle catalog price is 1300: Amazon has it for 899. Iron (catalog 2200) is dearer online."""
    calls = 0

    def __init__(self):
        pass

    def search_json(self, system, user, domains, max_uses=10):
        FakeClaude.calls += 1
        assert "amazon.in" in domains
        return {"items": [
            {"name": "Electric kettle", "store": "Amazon", "title": "1.5L kettle", "price": 899, "url": "https://www.amazon.in/dp/X"},
            {"name": "Iron and board", "store": "Flipkart", "price": 3100, "url": "https://www.flipkart.com/p/Y"},
            {"name": "Nonsense", "price": 0}]}


@pytest.fixture
def first_accept(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "pricing_mode", "first_accept")


def fake_ai(monkeypatch):
    import app.services.compare as cm
    FakeClaude.calls = 0
    monkeypatch.setattr(cm, "get_llm", lambda: FakeClaude())


def setup(client, vendors=("Goa Home Supplies", "Panjim Traders")):
    pid = client.post("/properties", json=VILLA).json()["id"]
    for i, name in enumerate(vendors):
        client.post("/vendors", json={"name": name, "email": f"v{i}@example.com", "cities": ["Goa"]})
    client.post("/vendors", json={"name": "Mumbai Mart", "email": "c@example.com", "cities": ["Mumbai"]})  # other city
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
    online = prs["Online (Amazon / Flipkart)"]
    assert online["buy_online"] and online["status"] == "approved"
    assert [l["name"] for l in online["lines"]] == ["Electric kettle"]
    assert online["lines"][0]["buy_url"] == "https://www.amazon.in/dp/X" and online["quoted_total"] == 899
    for v in ("Goa Home Supplies", "Panjim Traders"):
        assert prs[v]["status"] == "sent" and [l["name"] for l in prs[v]["lines"]] == ["Iron and board"]
    assert len(sent) == 2 and "2200" in sent[0][3] and "fixed prices" in sent[0][3]

    # vendor page: fixed price, no price entry
    view = client.get(f"/vendor/r/{token(prs['Panjim Traders'])}/data").json()
    assert view["can_accept"] and view["lines"][0]["unit_price"] == 2200
    # online request has no vendor page
    assert client.get(f"/vendor/r/{token(online)}/data").status_code == 404

    # Panjim accepts first -> confirmed; Goa's request closes and Goa is told
    line = prs["Panjim Traders"]["lines"][0]["id"]
    view = client.post(f"/vendor/r/{token(prs['Panjim Traders'])}/accept", json={"line_ids": [line], "eta": "2026-12-10"}).json()
    assert view["status"] == "quote_review" and view["quoted_total"] == 2200
    client.post(f"/purchase-requests/{prs['Panjim Traders']['id']}/approve", json={})
    goa = client.get(f"/purchase-requests/{prs['Goa Home Supplies']['id']}").json()
    assert goa["status"] == "cancelled" and goa["lines"][0]["note"] == "Supplied by another vendor"
    assert any(m[1] == "v0@example.com" and "already been supplied" in m[3] for m in sent)
    # Goa is too late
    late = client.post(f"/vendor/r/{token(goa)}/accept", json={"line_ids": [goa["lines"][0]["id"]]})
    assert late.status_code in (404, 409)

    # team buys the kettle online
    assert findings(client, pid) == {"Electric kettle": "requested", "Iron and board": "ordered"}
    out = client.post(f"/purchase-requests/{online['id']}/bought", json={"order_id": "403-123"}).json()
    assert out["status"] == "confirmed" and out["external_order_id"] == "403-123"
    assert findings(client, pid) == {"Electric kettle": "ordered", "Iron and board": "ordered"}

    plan = client.get(f"/purchase-requests/{online['id']}/plan").json()
    rows = {r["name"]: r for r in plan["rows"]}
    assert rows["Electric kettle"]["source"] == "Amazon (online)" and rows["Electric kettle"]["state"] == "bought"
    assert rows["Iron and board"]["source"] == "Panjim Traders" and rows["Iron and board"]["state"] == "ordered"
    assert plan["online_saving"] == 401


def test_partial_accept_and_decline_reopens(client, sent, first_accept):
    pid = setup(client)        # no AI key: nothing checked online, everything to vendors
    prs = list(by_vendor(client, pid).values())
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    prs = by_vendor(client, pid)
    assert "Online (Amazon / Flipkart)" not in prs
    goa, pan = prs["Goa Home Supplies"], prs["Panjim Traders"]
    kettle = {l["name"]: l["id"] for l in goa["lines"]}["Electric kettle"]
    # Goa takes the kettle only, then the team confirms
    client.post(f"/vendor/r/{token(goa)}/accept", json={"line_ids": [kettle]})
    assert findings(client, pid) == {"Electric kettle": "requested", "Iron and board": "requested"}
    client.post(f"/purchase-requests/{goa['id']}/approve", json={})
    assert findings(client, pid) == {"Electric kettle": "ordered", "Iron and board": "requested"}  # Panjim may still take the iron
    view = client.get(f"/vendor/r/{token(pan)}/data").json()
    assert [l["name"] for l in view["lines"] if l["available"] is None] == ["Iron and board"]
    # Panjim can't supply anything -> iron goes back on the list
    view = client.post(f"/vendor/r/{token(pan)}/accept", json={"line_ids": []}).json()
    assert view["status"] == "cancelled"
    assert findings(client, pid) == {"Electric kettle": "ordered", "Iron and board": "open"}


def test_no_vendor_buys_online_only_what_is_cheaper(client, sent, monkeypatch):
    fake_ai(monkeypatch)
    pid = setup(client, vendors=())
    prs = client.get("/purchase-requests", params={"property_id": pid}).json()
    assert len(prs) == 1 and prs[0]["buy_online"]
    out = client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={}).json()
    assert out["status"] == "approved" and [l["name"] for l in out["lines"]] == ["Electric kettle"]
    assert findings(client, pid) == {"Electric kettle": "requested", "Iron and board": "open"}


def test_team_declines_acceptance_items_go_back_to_other_vendor(client, sent, first_accept):
    pid = setup(client)
    prs = list(by_vendor(client, pid).values())
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    prs = by_vendor(client, pid)
    goa, pan = prs["Goa Home Supplies"], prs["Panjim Traders"]
    client.post(f"/vendor/r/{token(goa)}/accept", json={"line_ids": [l["id"] for l in goa["lines"]],
                                                         "prices": {str(goa["lines"][0]["id"]): 5000}})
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
    assert len(f) == 1 and f[0]["unit_price_estimate"] == 1300 and f[0]["category"] == "Kitchen"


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
    """Kettle: catalog 1300, Amazon 899, Goa 850 -> Goa. Iron: catalog 2200, Flipkart 3100, Panjim 2100,
    Goa can't -> Panjim. Unpicked/no-reply vendors are told."""
    fake_ai(monkeypatch)
    pid = setup(client, vendors=("Goa Home Supplies", "Panjim Traders", "Mapusa Mart"))
    prs = list(by_vendor(client, pid).values())
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    prs = by_vendor(client, pid)
    assert "Online (Amazon / Flipkart)" not in prs                    # nothing decided yet
    goa, pan = prs["Goa Home Supplies"], prs["Panjim Traders"]
    assert goa["status"] == "sent" and goa["reply_by"] and len(goa["lines"]) == 2
    assert "best price gets the order" in sent[0][3]
    ids = lambda pr: {l["name"]: l["id"] for l in pr["lines"]}
    v = client.post(f"/vendor/r/{token(goa)}/accept", json={"line_ids": [ids(goa)["Electric kettle"]],
                    "prices": {str(ids(goa)["Electric kettle"]): 850}}).json()
    assert v["status"] == "quote_review"
    client.post(f"/vendor/r/{token(pan)}/accept", json={"line_ids": list(ids(pan).values()),
                "prices": {str(ids(pan)["Iron and board"]): 2100}})
    # Panjim's kettle at catalog 1300 doesn't take it from Goa: nothing is taken before the decision
    plan = client.get(f"/purchase-requests/{goa['id']}/plan").json()
    assert plan["mode"] == "best_price" and plan["deciding"] and not plan["ready"]      # Mapusa hasn't replied
    rec = {o["name"]: o for o in plan["offers"]}
    assert rec["Electric kettle"]["recommended"] == str(goa["id"])
    assert rec["Iron and board"]["recommended"] == str(pan["id"])

    # override: buy the kettle on Amazon instead
    client.post(f"/purchase-requests/{goa['id']}/decide", json={"choices": {rec["Electric kettle"]["key"]: "online"}})
    prs = by_vendor(client, pid)
    assert prs["Panjim Traders"]["status"] == "confirmed" and prs["Panjim Traders"]["quoted_total"] == 2100
    assert prs["Goa Home Supplies"]["status"] == "cancelled" and prs["Mapusa Mart"]["status"] == "cancelled"
    online = prs["Online (Amazon / Flipkart)"]
    assert online["status"] == "approved" and online["quoted_total"] == 899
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
                "prices": {str(ids["Iron and board"]): 2600}})          # iron above catalog
    client.post(f"/vendor/r/{token(pan)}/accept", json={"line_ids": []})  # can't supply
    plan = client.get(f"/purchase-requests/{goa['id']}/plan").json()
    assert plan["ready"]                                                  # everyone replied
    iron = next(o for o in plan["offers"] if o["name"] == "Iron and board")
    assert iron["over_catalog"] and iron["recommended"] == str(goa["id"])
    # team says no to the expensive iron
    client.post(f"/purchase-requests/{goa['id']}/decide", json={"choices": {iron["key"]: "none"}})
    assert findings(client, pid) == {"Electric kettle": "ordered", "Iron and board": "open"}
    goa = client.get(f"/purchase-requests/{goa['id']}").json()
    assert goa["status"] == "confirmed" and goa["quoted_total"] == 1300


class BothStores(FakeClaude):
    """The same kettle on Amazon and Flipkart (twice on Flipkart: the cheaper listing is kept)."""

    def search_json(self, system, user, domains, max_uses=10):
        assert "flipkart.com" in domains and "EVERY site" in system
        return {"items": [
            {"name": "Electric kettle", "store": "Amazon.in", "price": 899, "url": "https://www.amazon.in/dp/X"},
            {"name": "Electric kettle", "store": "flipkart", "price": 949, "url": "https://www.flipkart.com/p/A"},
            {"name": "Electric kettle", "store": "Flipkart", "price": 875, "url": "https://www.flipkart.com/p/B"}]}


def test_online_prices_from_every_store(client, sent, monkeypatch, first_accept):
    import app.services.compare as cm
    monkeypatch.setattr(cm, "get_llm", lambda: BothStores())
    pid = setup(client)
    pr = next(iter(by_vendor(client, pid).values()))
    plan = client.post(f"/purchase-requests/{pr['id']}/online-prices").json()
    kettle = next(r for r in plan["rows"] if r["name"] == "Electric kettle")
    assert [(x["store"], x["price"]) for x in kettle["online_all"]] == [("Flipkart", 875), ("Amazon", 899)]
    assert kettle["online"]["store"] == "Flipkart" and kettle["cheaper_online"]


def test_catalog_search_name_is_sent_to_the_online_check(client, sent, monkeypatch, first_accept):
    import app.services.compare as cm
    seen = []

    class Spy(FakeClaude):
        def search_json(self, system, user, domains, max_uses=10):
            seen.append(user)
            return {"items": []}

    monkeypatch.setattr(cm, "get_llm", lambda: Spy())
    kettle = next(i for i in client.get("/catalog").json() if i["name"] == "Electric kettle")
    assert kettle["search_name"] is None
    r = client.patch(f"/catalog/{kettle['id']}", json={"search_name": "Prestige PKOSS 1.5L kettle"})
    assert r.json()["search_name"] == "Prestige PKOSS 1.5L kettle"
    pid = setup(client)
    pr = next(iter(by_vendor(client, pid).values()))
    client.post(f"/purchase-requests/{pr['id']}/online-prices")
    assert '"search_for": "Prestige PKOSS 1.5L kettle"' in seen[0]
    assert seen[0].count("search_for") == 1                     # only items that have one
