"""Canadian master list: import, decor never auto-added, order document, carts, price flags."""
from app.services.compare import price_flag

CSV = """Name,Category,Price,Rule,Qty,Store,Link,Item type,Decor
Electric kettle 1.7L,Kitchen,35,Fixed,1,Amazon,https://www.amazon.ca/dp/B0ABCDEFGH,kettle,
Duvet cover,Bedroom,40,Per bed,1,IKEA,,duvet cover,
Bath towel set,Bath,45,Per bedroom,1,Costco,,bath towel set,
Plunger set,Bath,18,Per bathroom,1,Walmart,,plunger set,
Table lamp,Decor,40,Fixed,1,HomeSense,,lamp,yes
"""


def _prop(client):
    r = client.post("/properties", json={"code": "TOR-1", "name": "Bay 617", "bedrooms": 2, "bathrooms": 1,
                                         "beds": 3, "max_guests": 6, "has_kitchen": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_import_replaces_and_flags_decor(client):
    r = client.post("/catalog/import?replace=true", files={"file": ("list.csv", CSV, "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["errors"] == [] and body["created"] + body["updated"] == 5 and body["hidden"] > 0
    items = {i["name"]: i for i in client.get("/catalog").json()}
    assert set(items) == {"Electric kettle 1.7L", "Duvet cover", "Bath towel set", "Plunger set", "Table lamp"}
    assert items["Table lamp"]["is_decor"] is True
    assert items["Duvet cover"]["qty_rule"] == "per_bed"


def test_import_reports_bad_rows(client):
    bad = "Name,Price,Rule\nKettle,0,Fixed\nToaster,20,Weekly\n"
    r = client.post("/catalog/import", files={"file": ("x.csv", bad, "text/csv")}).json()
    assert r["created"] == 0 and len(r["errors"]) == 2


def test_decor_is_never_a_finding_and_order_document_lists_it(client):
    client.post("/catalog/import?replace=true", files={"file": ("list.csv", CSV, "text/csv")})
    pid = _prop(client)
    ins = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "Anu", "submit": True, "items": []})
    assert ins.status_code in (200, 201), ins.text
    names = [f["name"] for f in client.get(f"/properties/{pid}/findings").json()]
    assert "Table lamp" not in names
    assert "Duvet cover" in names
    doc = client.get(f"/properties/{pid}/order-document").json()
    assert [d["item"] for d in doc["decor_to_pick"]] == ["Table lamp"]
    assert client.get(f"/properties/{pid}/order-document.csv").status_code == 200


def test_price_flag():
    assert price_flag(100, None) == "no_online_price"
    assert price_flag(100, 126) == "over_typical"
    assert price_flag(100, 125) is None
    assert price_flag(100, 80) is None
