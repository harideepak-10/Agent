"""Quote comparison across vendors, online prices, choosing a vendor, catalog delete."""
from app.llm import AnthropicClient
from app.services import compare
from tests.test_flow import VILLA, checklist, full_inspection


def setup(client):
    pid = client.post("/properties", json=VILLA).json()["id"]
    a = client.post("/vendors", json={"name": "Goa Home Supplies", "email": "a@example.com", "cities": ["Goa"]}).json()
    b = client.post("/vendors", json={"name": "Panjim Traders", "email": "b@example.com", "cities": ["Goa"]}).json()
    client.post("/vendors", json={"name": "Mumbai Mart", "email": "c@example.com", "cities": ["Mumbai"]})  # other city
    cl = checklist(client, pid)
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True,
               "items": full_inspection(cl, kettle=(0, 0), iron=(0, 0))})
    return pid, a, b


def quote(client, pr, prices):
    lines = [{"line_id": l["id"], **({"unit_price": prices[l["name"]]} if prices.get(l["name"]) else {"available": False})}
             for l in pr["lines"]]
    token = pr["vendor_link"].rsplit("/", 1)[1]
    return client.post(f"/vendor/r/{token}/quote", json={"lines": lines}).json()


def test_compare_and_choose(client, sent):
    pid, a, b = setup(client)
    prs = client.get("/purchase-requests", params={"property_id": pid}).json()
    assert len(prs) == 2 and len({p["group_id"] for p in prs}) == 1          # Mumbai Mart not asked
    assert sorted(prs[0]["group_vendors"]) == ["Goa Home Supplies", "Panjim Traders"]
    assert prs[0]["vendor_email"] in ("a@example.com", "b@example.com")

    # one approval sends to both
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    prs = {p["vendor_name"]: p for p in client.get("/purchase-requests", params={"property_id": pid}).json()}
    assert {p["status"] for p in prs.values()} == {"sent"} and len(sent) == 2

    # quotes don't auto-confirm while comparing
    v1 = quote(client, prs["Goa Home Supplies"], {"Electric kettle": 1400, "Iron and board": 2300})
    v2 = quote(client, prs["Panjim Traders"], {"Electric kettle": 1100})          # no iron
    assert v1["status"] == "quote_review" and v2["status"] == "quote_review"

    cmp = client.get(f"/purchase-requests/{prs['Goa Home Supplies']['id']}/comparison").json()
    assert cmp["recommendation"]["vendor"] == "Goa Home Supplies"           # only complete quote
    kettle = next(r for r in cmp["rows"] if r["name"] == "Electric kettle")
    assert kettle["best"]["source"] == "Panjim Traders" and kettle["estimate"] == 1300

    # online prices (AI web search, faked here)
    class FakeClaude(AnthropicClient):
        def __init__(self): pass
        def search_json(self, system, user, domains, max_uses=10):
            assert "amazon.in" in domains
            return {"items": [{"name": "Electric kettle", "store": "Amazon", "title": "1.5L kettle", "price": 899,
                               "url": "https://www.amazon.in/dp/X"}, {"name": "Iron and board", "price": 0}]}
    import app.services.compare as cm
    cm_get = cm.get_llm
    cm.get_llm = lambda: FakeClaude()
    try:
        cmp = client.post(f"/purchase-requests/{prs['Goa Home Supplies']['id']}/online-prices").json()
    finally:
        cm.get_llm = cm_get
    kettle = next(r for r in cmp["rows"] if r["name"] == "Electric kettle")
    assert kettle["online"]["price"] == 899 and kettle["best"]["source"] == "Amazon (online)"
    assert cmp["recommendation"]["cheaper_online"] == ["Electric kettle"]

    # choose Goa Home Supplies -> confirmed; Panjim Traders closed and told
    out = client.post(f"/purchase-requests/{prs['Goa Home Supplies']['id']}/choose", json={}).json()
    assert out["status"] == "confirmed"
    other = client.get(f"/purchase-requests/{prs['Panjim Traders']['id']}").json()
    assert other["status"] == "cancelled" and "Not selected" in other["events"][-1]["note"]
    statuses = {f["name"]: f["status"] for f in client.get(f"/properties/{pid}/findings").json()}
    assert statuses == {"Electric kettle": "ordered", "Iron and board": "ordered"}


def test_choose_vendor_missing_item_reopens_it(client, sent):
    pid, a, b = setup(client)
    prs = client.get("/purchase-requests", params={"property_id": pid}).json()
    client.post(f"/purchase-requests/{prs[0]['id']}/approve", json={})
    prs = {p["vendor_name"]: p for p in client.get("/purchase-requests", params={"property_id": pid}).json()}
    quote(client, prs["Panjim Traders"], {"Electric kettle": 1100})
    client.post(f"/purchase-requests/{prs['Panjim Traders']['id']}/choose", json={})
    statuses = {f["name"]: f["status"] for f in client.get(f"/properties/{pid}/findings").json()}
    assert statuses == {"Electric kettle": "ordered", "Iron and board": "open"}


def test_reject_whole_comparison_reopens_items(client, sent):
    pid, a, b = setup(client)
    prs = client.get("/purchase-requests", params={"property_id": pid}).json()
    client.post(f"/purchase-requests/{prs[0]['id']}/reject", json={"reason": "not now"})
    # the other vendor's request still covers the items
    assert {f["status"] for f in client.get(f"/properties/{pid}/findings").json()} == {"requested"}
    client.post(f"/purchase-requests/{prs[1]['id']}/reject", json={"reason": "not now"})
    assert {f["status"] for f in client.get(f"/properties/{pid}/findings").json()} == {"open"}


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
