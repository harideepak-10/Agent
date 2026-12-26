from app.db import SessionLocal
from app.models import StoredFile
from app.services.catalog_extract import merge_duplicate_products
from tests.test_accounts import login


class FakeMergeLLM:
    def __init__(self, groups):
        self.groups = groups
        self.prompt = None

    def complete_json(self, system, prompt):
        self.prompt = prompt
        return {"duplicate_groups": self.groups}


def test_semantic_duplicates_across_documents_are_merged_without_adding_quantities():
    llm = FakeMergeLLM([[0, 1]])
    rows = [
        {
            "name": "Hair dryer",
            "category": "Washroom",
            "quantity": 1,
            "unit": "pcs",
            "store": "Amazon",
            "source_filename": "Airbnb Checklist.pdf",
            "confidence": 0.9,
        },
        {
            "name": "Hairdryer - 1 piece",
            "category": "Washroom",
            "quantity": 1,
            "unit": "pcs",
            "description": "Hair dryer for guest use",
            "store": "At house",
            "source_filename": "Initial Set Up Checklist.pdf",
            "confidence": 0.95,
        },
        {
            "name": "Hand towel",
            "category": "Washroom",
            "quantity": 2,
            "unit": "pcs",
            "source_filename": "Initial Set Up Checklist.pdf",
            "confidence": 0.9,
        },
    ]

    merged = merge_duplicate_products(rows, llm=llm)

    assert len(merged) == 2
    hair_dryer = next(row for row in merged if "dryer" in row["name"].lower())
    assert hair_dryer["quantity"] == 1  # repeated source rows are not summed
    assert set(hair_dryer["source_filenames"]) == {
        "Airbnb Checklist.pdf",
        "Initial Set Up Checklist.pdf",
    }
    assert "Amazon" in hair_dryer["store"]
    assert "At house" in hair_dryer["store"]
    assert "Hand towel" in {row["name"] for row in merged}


def test_semantic_merge_never_combines_different_room_categories():
    llm = FakeMergeLLM([[0, 1]])
    rows = [
        {"name": "Garbage bin", "category": "Washroom", "source_filename": "a.pdf"},
        {"name": "Garbage bin", "category": "Kitchen", "source_filename": "b.pdf"},
    ]

    merged = merge_duplicate_products(rows, llm=llm)

    assert len(merged) == 2
    assert {row["category"] for row in merged} == {"Washroom", "Kitchen"}


def test_catalog_confirmation_accepts_checklist_item_without_source_price(client):
    admin = login("admin@example.com", "admin-pass-123")
    attachment_key = "catalog-attachments/checklist-no-price"
    with SessionLocal() as db:
        db.add(StoredFile(
            key=attachment_key,
            content_type="application/pdf",
            size=1,
            data=b"x",
        ))
        db.commit()

    response = admin.post("/catalog/attachments/confirm", json={
        "attachment_keys": [attachment_key],
        "products": [{
            "name": "Body wash",
            "category": "Washroom",
            "quantity": 1,
            "unit": "pcs",
            "unit_price": None,
            "selected": True,
            "duplicate_status": "new",
        }],
    })

    assert response.status_code == 200, response.text
    assert response.json()["created_count"] == 1
    item = next(row for row in admin.get("/catalog").json() if row["name"] == "Body wash")
    assert item["unit_price_estimate"] == 0


def test_upload_endpoint_extracts_and_compares_all_selected_files(client, monkeypatch):
    from app.routers import catalog as catalog_router
    from app.services import catalog_extract

    admin = login("admin@example.com", "admin-pass-123")
    extracted_by_file = {
        "one.pdf": [{
            "name": "Hair dryer",
            "category": "Washroom",
            "quantity": 1,
            "unit": "pcs",
            "store": "Amazon",
            "confidence": 0.9,
        }],
        "two.pdf": [{
            "name": "Hairdryer - 1 piece",
            "category": "Washroom",
            "quantity": 1,
            "unit": "pcs",
            "store": "At house",
            "confidence": 0.95,
        }],
    }

    def fake_extract(filename, data, content_type, db=None):
        return [dict(row) for row in extracted_by_file[filename]]

    monkeypatch.setattr(catalog_router, "extract_products", fake_extract)
    original_merge = catalog_extract.merge_duplicate_products
    monkeypatch.setattr(
        catalog_extract,
        "merge_duplicate_products",
        lambda rows, llm=None: original_merge(
            rows, llm=FakeMergeLLM([[0, 1]])
        ),
    )

    response = admin.post(
        "/catalog/attachments/extract",
        files=[
            ("files", ("one.pdf", b"first", "application/pdf")),
            ("files", ("two.pdf", b"second", "application/pdf")),
        ],
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total_files"] == 2
    assert payload["total_products"] == 1
    assert "one.pdf" in payload["products"][0]["source_filename"]
    assert "two.pdf" in payload["products"][0]["source_filename"]
