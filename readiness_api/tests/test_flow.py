"""End-to-end: property → inspection → AI findings → purchase request → vendor accepts → delivery → installed."""
from app import stores
from app.routers import inspections as insp_router

VILLA = {"code": "TOR-0142", "name": "Sea Breeze", "property_type": "villa", "bedrooms": 3, "bathrooms": 2,
         "beds": 4, "max_guests": 8, "has_kitchen": True, "self_checkin": False, "street": "12 Lakeshore Road",
         "city": "Toronto", "postal_code": "M5V 2T6", "country": "Canada", "site_contact_name": "Suresh",
         "site_contact_phone": "+1 416 555 0100"}


def checklist(client, pid):
    return {c["key"]: c for c in client.get(f"/properties/{pid}/checklist").json()}


def full_inspection(cl, **override):
    """Everything present except what's overridden."""
    items = []
    for key, c in cl.items():
        present, damaged = override.get(key, (c["required_qty"], 0))
        items.append({"catalog_item_id": c["catalog_item_id"], "present_qty": present, "damaged_qty": damaged})
    return items


def test_auth_required(client):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as anon:
        assert anon.get("/properties").status_code == 401
        assert anon.get("/health").status_code == 200


def test_property_crud_and_checklist(client):
    r = client.post("/properties", json=VILLA)
    assert r.status_code == 201
    pid = r.json()["id"]
    assert r.json()["stage"] == "awaiting_inspection"
    assert client.post("/properties", json=VILLA).status_code == 409
    cl = checklist(client, pid)
    assert cl["smoke_detector"]["required_qty"] == 4      # 3 bedrooms + 1
    assert cl["sheet_set"]["required_qty"] == 8           # 2 per bed
    assert cl["bath_towel_set"]["required_qty"] == 3      # 1 per bedroom
    assert "key_lockbox" in cl and "kettle" in cl         # always on the list until marked "not needed"


def test_full_vendor_flow(client, sent):
    pid = client.post("/properties", json=VILLA).json()["id"]
    vendor = client.post("/vendors", json={"name": "Goa Home Supplies", "email": "shop@example.com",
                                           "channel": "email", "categories": ["*"], "cities": ["toronto"]}).json()
    cl = checklist(client, pid)
    items = full_inspection(cl, co_detector=(0, 0), sheet_set=(6, 1), bath_towel_set=(1, 0))
    items.append({"name": "Bathroom mirror", "category": "Bathroom", "condition": "damaged",
                  "present_qty": 1, "damaged_qty": 1, "needed_qty": 1, "notes": "cracked"})
    insp = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "Anu", "items": items}).json()
    res = client.post(f"/inspections/{insp['id']}/submit").json()
    f = {x["name"]: x for x in res["findings"]}
    assert f["Carbon monoxide detector"]["shortfall_qty"] == 1
    assert f["Sheet set"]["shortfall_qty"] == 3           # 8 needed, 5 usable
    assert f["Bath towel set"]["shortfall_qty"] == 2      # 3 needed, 1 present
    assert f["Bathroom mirror"]["reason"] == "damaged"

    # the mirror isn't in the catalog, so it has no price and waits for the team to set one (dismissed here)
    assert f["Bathroom mirror"]["status"] == "open"
    client.patch(f"/findings/{f['Bathroom mirror']['id']}", json={"status": "dismissed"})

    # agent drafted a request; nothing is sent before approval
    prs = client.get("/purchase-requests", params={"property_id": pid}).json()
    assert len(prs) == 1 and prs[0]["status"] == "pending_approval" and not sent
    pr = prs[0]
    assert client.get(f"/properties/{pid}/readiness").json()["stage"] == "purchasing"

    pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={"approved_by": "Deepak"}).json()
    assert pr["status"] == "sent" and sent[0][1] == "shop@example.com"
    assert pr["vendor_link"] in sent[0][3]

    # vendor opens their link and accepts everything at the catalog prices
    token = pr["vendor_link"].rsplit("/", 1)[1]
    view = client.get(f"/vendor/r/{token}/data").json()
    assert view["can_accept"] and view["open_total"] == pr["estimate_total"]
    view = client.post(f"/vendor/r/{token}/accept", json={"line_ids": [l["id"] for l in view["lines"]], "eta": "2026-12-10"}).json()
    assert view["status"] == "quote_review" and view["quoted_total"] == pr["estimate_total"]
    # vendor can't dispatch until the team confirms
    assert client.post(f"/vendor/r/{token}/status", json={"status": "dispatched"}).status_code == 409
    pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={}).json()
    assert pr["status"] == "confirmed" and sent[-1][2].startswith("Order confirmed")
    assert client.get(f"/properties/{pid}/readiness").json()["stage"] == "in_transit"

    client.post(f"/vendor/r/{token}/status", json={"status": "dispatched", "carrier": "Own van"})
    view = client.post(f"/vendor/r/{token}/status", json={"status": "delivered"}).json()
    assert view["status"] == "delivered"
    assert client.post(f"/vendor/r/{token}/status", json={"status": "installed"}).status_code == 422
    assert client.get(f"/properties/{pid}/readiness").json()["stage"] == "awaiting_install"

    pr = client.post(f"/purchase-requests/{pr['id']}/status", json={"status": "installed", "actor": "Anu"}).json()
    assert pr["status"] == "installed"
    assert [e["status"] for e in pr["events"]][-1] == "installed"
    r = client.get(f"/properties/{pid}/readiness").json()
    assert r["stage"] == "ready" and r["open_findings"] == 0


def test_team_records_acceptance_and_declined_item_reopens(client, sent):
    pid = client.post("/properties", json=VILLA).json()["id"]
    client.post("/vendors", json={"name": "Shop", "email": "s@example.com", "categories": ["*"]})
    cl = checklist(client, pid)
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True,
               "items": full_inspection(cl, co_detector=(0, 0), first_aid_kit=(0, 0))})
    pr = client.get("/purchase-requests", params={"property_id": pid}).json()[0]
    pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={"approved_by": "D"}).json()
    co = next(l for l in pr["lines"] if l["name"].startswith("Carbon"))
    pr = client.post(f"/purchase-requests/{pr['id']}/accept", json={"line_ids": [co["id"]], "prices": {str(co["id"]): 50}}).json()
    assert pr["status"] == "quote_review" and pr["quoted_total"] == co["qty"] * 50          # vendor's own price
    assert client.post(f"/purchase-requests/{pr['id']}/accept", json={"line_ids": [], "prices": {}}).status_code == 409
    pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={}).json()
    assert pr["status"] == "confirmed"
    findings = {f["name"]: f["status"] for f in client.get(f"/properties/{pid}/findings").json()}
    assert findings["First aid kit"] == "open" and findings["Carbon monoxide detector"] == "ordered"


def test_send_failure_keeps_request_approved_with_link(client):
    pid = client.post("/properties", json=VILLA).json()["id"]
    client.post("/vendors", json={"name": "Shop", "email": "s@example.com", "categories": ["*"]})
    cl = checklist(client, pid)
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True,
               "items": full_inspection(cl, kettle=(0, 0))})
    pr = client.get("/purchase-requests", params={"property_id": pid}).json()[0]
    pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={"approved_by": "D"}).json()
    assert pr["status"] == "approved"                    # SMTP not configured in tests
    assert "send_failed" in [e["status"] for e in pr["events"]]


def test_online_store_flow(client):
    class FakeStore:
        def place_order(self, reference, items, shipping):
            self.items = items
            return {"id": "ORD-1", "status": "confirmed", "total": 1234}
        def get_order(self, external_id):
            return {"status": "shipped", "carrier": "Delhivery", "tracking_number": "DL1"}
    store = FakeStore()
    stores.set_store(store)
    try:
        pid = client.post("/properties", json=VILLA).json()["id"]
        client.post("/vendors", json={"name": "Online", "channel": "online_store", "categories": ["*"]})
        cl = checklist(client, pid)
        client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True,
                   "items": full_inspection(cl, iron=(0, 0))})
        pr = client.get("/purchase-requests", params={"property_id": pid}).json()[0]
        pr = client.post(f"/purchase-requests/{pr['id']}/approve", json={"approved_by": "D"}).json()
        assert pr["status"] == "confirmed" and pr["external_order_id"] == "ORD-1"
        pr = client.post(f"/purchase-requests/{pr['id']}/refresh").json()
        assert pr["status"] == "dispatched" and pr["tracking_number"] == "DL1"
        bad = client.post("/webhooks/store", json={"external_order_id": "ORD-1", "status": "delivered"})
        assert bad.status_code == 401
        pr = client.post("/webhooks/store", headers={"X-Webhook-Secret": "whsec"},
                         json={"external_order_id": "ORD-1", "status": "delivered"}).json()
        assert pr["status"] == "delivered"
    finally:
        stores.set_store(None)


def test_ai_adds_findings_from_notes(client, monkeypatch):
    class FakeLLM:
        def complete_json(self, system, user):
            assert "curtain" in user.lower()
            return {"summary": "Mostly ready; bedroom 2 curtains torn.",
                    "extra_findings": [{"name": "Curtains (bedroom 2)", "category": "Bedroom", "qty": 2,
                                        "detail": "torn", "estimated_unit_price": 900}]}
    monkeypatch.setattr(insp_router, "get_llm", lambda: FakeLLM())
    pid = client.post("/properties", json=VILLA).json()["id"]
    cl = checklist(client, pid)
    res = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": False,
                      "general_notes": "Curtain in bedroom 2 is torn", "items": full_inspection(cl)}).json()
    out = client.post(f"/inspections/{res['id']}/submit").json()
    assert out["ai_used"] and out["summary"].startswith("Mostly ready")
    ai = [f for f in out["findings"] if f["source"] == "ai"]
    assert ai and ai[0]["shortfall_qty"] == 2


def test_no_vendor_request_stays_active_and_prevents_double_ordering(client, sent):
    pid = client.post("/properties", json=VILLA).json()["id"]
    cl = checklist(client, pid)
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True,
               "items": full_inspection(cl, kettle=(0, 0))})
    # No vendor: the draft is a comparison plan, not a preselected online order.
    draft = client.get("/purchase-requests", params={"property_id": pid}).json()
    assert len(draft) == 1 and not draft[0]["buy_online"]
    out = client.post(f"/purchase-requests/{draft[0]['id']}/approve", json={}).json()
    assert out["status"] == "approved" and not out["buy_online"]
    plan = client.get(f"/purchase-requests/{draft[0]['id']}/plan").json()
    assert plan["deciding"] and plan["vendor_columns"] == []
    assert client.get(f"/properties/{pid}/readiness").json()["stage"] == "purchasing"
    assert client.get(f"/properties/{pid}/findings").json()[0]["status"] == "requested"
    client.post("/vendors", json={"name": "Shop", "email": "s@example.com", "categories": ["Kitchen"]})
    out = client.post(f"/properties/{pid}/purchase-requests/auto").json()
    assert out["created"] == [] and out["unassigned_findings"] == []
    res = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "B", "submit": True,
                      "items": full_inspection(cl, kettle=(0, 0))}).json()
    insp = client.get(f"/inspections/{res['id']}").json()
    assert insp["status"] == "analyzed"
    open_f = client.get(f"/properties/{pid}/findings", params={"status": "open"}).json()
    assert open_f == []


def test_photo_upload(client):
    pid = client.post("/properties", json=VILLA).json()["id"]
    insp = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A"}).json()
    r = client.post(f"/inspections/{insp['id']}/photos", files={"file": ("a.png", b"\x89PNG....", "image/png")},
                    data={"caption": "kitchen"})
    assert r.status_code == 201 and r.json()["url"].startswith("https://api.example.com/media/")
    assert client.post(f"/inspections/{insp['id']}/photos",
                       files={"file": ("a.txt", b"hi", "text/plain")}).status_code == 415


def test_cover_is_newest_inspection_photo(client):
    pid = client.post("/properties", json=VILLA).json()["id"]
    other = client.post("/properties", json={**VILLA, "code": "NOPHOTO-1"}).json()["id"]
    assert client.get(f"/properties/{pid}").json()["cover_url"] is None
    insp = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A"}).json()
    client.post(f"/inspections/{insp['id']}/photos", files={"file": ("a.png", b"\x89PNG....", "image/png")})
    newest = client.post(f"/inspections/{insp['id']}/photos", files={"file": ("b.png", b"\x89PNG....", "image/png")}).json()["url"]
    covers = {p["id"]: p["cover_url"] for p in client.get("/properties").json()}
    assert covers == {pid: newest, other: None}
    assert client.get(f"/properties/{pid}").json()["cover_url"] == newest
    assert client.get(f"/properties/{pid}/readiness").json()["property"]["cover_url"] == newest


def test_uploaded_property_photo_beats_inspection_photo(client):
    pid = client.post("/properties", json=VILLA).json()["id"]
    insp = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A"}).json()
    from_insp = client.post(f"/inspections/{insp['id']}/photos", files={"file": ("a.png", b"\x89PNG....", "image/png")}).json()["url"]
    assert client.post(f"/properties/{pid}/photo", files={"file": ("x.txt", b"hi", "text/plain")}).status_code == 415
    first = client.post(f"/properties/{pid}/photo", files={"file": ("p.jpg", b"\xff\xd8one", "image/jpeg")}).json()
    assert first["has_photo"] and "/media/properties/" in first["cover_url"]
    second = client.post(f"/properties/{pid}/photo", files={"file": ("q.jpg", b"\xff\xd8two", "image/jpeg")}).json()
    assert second["cover_url"] != first["cover_url"]
    media = lambda url: "/media/" + url.split("/media/", 1)[1]
    assert client.get(media(second["cover_url"])).content == b"\xff\xd8two"
    assert client.get(media(first["cover_url"])).status_code == 404  # the replaced file is deleted
    assert client.get("/properties").json()[0]["cover_url"] == second["cover_url"]
    cleared = client.delete(f"/properties/{pid}/photo").json()
    assert cleared["has_photo"] is False and cleared["cover_url"] == from_insp


def test_photos_are_kept_in_the_database_and_shrunk(client):
    import io
    import os
    from PIL import Image
    from app.config import settings
    from app.db import SessionLocal
    from app.models import StoredFile

    big = io.BytesIO()
    Image.new("RGB", (4000, 3000), (200, 170, 120)).save(big, "PNG")
    pid = client.post("/properties", json=VILLA).json()["id"]
    cover = client.post(f"/properties/{pid}/photo", files={"file": ("big.png", big.getvalue(), "image/png")}).json()["cover_url"]
    assert cover.endswith(".jpg")
    key = cover.split("/media/", 1)[1]
    res = client.get(f"/media/{key}")
    assert res.status_code == 200 and res.headers["content-type"] == "image/jpeg"
    assert "immutable" in res.headers["cache-control"]
    assert Image.open(io.BytesIO(res.content)).size == (1600, 1200)
    assert not os.path.exists(os.path.join(settings.upload_dir, key))   # nothing on disk to lose on deploy

    insp = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A"}).json()
    client.post(f"/inspections/{insp['id']}/photos", files={"file": ("a.png", big.getvalue(), "image/png")})
    with SessionLocal() as db:
        assert db.query(StoredFile).count() == 2
    assert client.delete(f"/properties/{pid}").status_code == 204
    with SessionLocal() as db:
        assert db.query(StoredFile).count() == 0                        # deleting the property removes its photos
    assert client.get(f"/media/{key}").status_code == 404
    assert client.get("/media/../app/main.py").status_code == 404


def test_prices_must_be_above_zero(client, sent):
    pid = client.post("/properties", json=VILLA).json()["id"]
    client.post("/vendors", json={"name": "Shop", "email": "s@example.com", "categories": ["*"]})
    cl = checklist(client, pid)
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True,
               "items": full_inspection(cl, kettle=(0, 0))})
    pr = client.get("/purchase-requests", params={"property_id": pid}).json()[0]
    assert client.post("/catalog", json={"key": "x", "name": "X", "category": "General", "unit_price_estimate": 0}).status_code == 422
    assert client.post(f"/properties/{pid}/findings", json={"name": "Lamp", "shortfall_qty": 1, "unit_price_estimate": 0}).status_code == 422



def test_not_needed_items_are_remembered(client, sent):
    pid = client.post("/properties", json=VILLA).json()["id"]
    cl = checklist(client, pid)
    items = [i for i in full_inspection(cl, key_lockbox=(0, 0), kettle=(0, 0))
             if i["catalog_item_id"] not in (cl["key_lockbox"]["catalog_item_id"], cl["kettle"]["catalog_item_id"])]
    items += [{"catalog_item_id": cl["key_lockbox"]["catalog_item_id"], "not_applicable": True},
              {"catalog_item_id": cl["kettle"]["catalog_item_id"], "not_applicable": True}]
    res = client.post(f"/properties/{pid}/inspections", json={"inspector_name": "A", "submit": True, "items": items}).json()
    findings = client.get(f"/properties/{pid}/findings").json()
    assert findings == []                                      # smart lock & no kitchen: nothing to buy
    cl2 = checklist(client, pid)
    assert cl2["key_lockbox"]["not_needed"] and cl2["kettle"]["not_needed"]
    assert not cl2["smoke_detector"]["not_needed"]
    assert client.get(f"/properties/{pid}").json()["excluded_items"] == sorted(
        [cl["key_lockbox"]["catalog_item_id"], cl["kettle"]["catalog_item_id"]])
    # next inspection doesn't mention them at all -> still not needed, still nothing to buy
    rest = [i for i in items if not i.get("not_applicable")]
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "B", "submit": True, "items": rest})
    assert [f for f in client.get(f"/properties/{pid}/findings").json() if f["status"] != "dismissed"] == []
    # inspector changes their mind: kettle counted again (0 present) -> kettle needed
    rest.append({"catalog_item_id": cl["kettle"]["catalog_item_id"], "present_qty": 0})
    client.post(f"/properties/{pid}/inspections", json={"inspector_name": "C", "submit": True, "items": rest})
    names = [f["name"] for f in client.get(f"/properties/{pid}/findings").json() if f["status"] in ("open", "requested")]
    assert names == ["Electric kettle (1.7 L)"]
    assert cl["key_lockbox"]["catalog_item_id"] in client.get(f"/properties/{pid}").json()["excluded_items"]
