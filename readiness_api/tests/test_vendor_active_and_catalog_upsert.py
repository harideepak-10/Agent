from app.db import SessionLocal
from app.models import StoredFile
from tests.test_accounts import login


def test_vendor_active_checkbox_api_round_trip(client):
    admin = login("admin@example.com", "admin-pass-123")
    created = admin.post("/vendors", json={
        "name": "Active Toggle Supplier",
        "email": "toggle@example.com",
        "active": True,
    })
    assert created.status_code == 201, created.text
    vendor_id = created.json()["id"]

    disabled = admin.patch(f"/vendors/{vendor_id}", json={"active": False})
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["active"] is False
    assert all(v["id"] != vendor_id for v in admin.get("/vendors").json())
    assert any(v["id"] == vendor_id and not v["active"] for v in admin.get("/vendors?include_inactive=true").json())

    enabled = admin.patch(f"/vendors/{vendor_id}", json={"active": True})
    assert enabled.status_code == 200 and enabled.json()["active"] is True
    assert any(v["id"] == vendor_id for v in admin.get("/vendors").json())


def test_catalog_confirmation_updates_existing_product_without_duplicate(client):
    admin = login("admin@example.com", "admin-pass-123")
    existing = admin.post("/catalog", json={
        "key": "wooden_dining_chair",
        "name": "Wooden Dining Chair",
        "category": "Furniture",
        "unit": "pcs",
        "qty": 2,
        "unit_price_estimate": 100,
        "store_sku": "CHAIR-01",
    })
    assert existing.status_code == 201, existing.text
    item_id = existing.json()["id"]

    attachment_key = "catalog-attachments/test-upload"
    with SessionLocal() as db:
        db.add(StoredFile(key=attachment_key, content_type="application/pdf", size=1, data=b"x"))
        db.commit()

    response = admin.post("/catalog/attachments/confirm", json={
        "attachment_keys": [attachment_key],
        "products": [{
            "name": "Wooden Dining Chair",
            "category": "Dining Furniture",
            "unit": "pcs",
            "quantity": 4,
            "unit_price": 125,
            "sku": "CHAIR-01",
            "selected": True,
            "duplicate_status": "already_exists",
            "matched_catalog_item": {"id": item_id, "name": "Wooden Dining Chair"},
        }],
    })
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["created_count"] == 0
    assert payload["updated_count"] == 1

    items = admin.get("/catalog").json()
    matching = [item for item in items if item["id"] == item_id]
    assert len(matching) == 1
    assert matching[0]["qty"] == 4
    assert matching[0]["unit_price_estimate"] == 125
    assert matching[0]["category"] == "Dining Furniture"
