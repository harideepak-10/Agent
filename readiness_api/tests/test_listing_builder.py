from io import BytesIO

from PIL import Image

from app.config import settings
from app.services import guesty


PROPERTY = {
    "code": "A37313", "name": "Bay 617", "property_type": "Apartment",
    "bedrooms": 2, "bathrooms": 1.5, "beds": 2, "max_guests": 4,
    "has_kitchen": True, "self_checkin": True,
    "street": "10 Bay Street", "city": "Toronto", "state": "Ontario",
    "postal_code": "M5J 2R8", "country": "Canada",
}


def _png():
    buf = BytesIO()
    Image.new("RGB", (20, 20), "white").save(buf, format="PNG")
    return buf.getvalue()


def test_listing_draft_generate_edit_approve_and_photo_workflow(client):
    prop = client.post("/properties", json=PROPERTY).json()
    pid = prop["id"]

    generated = client.post(f"/properties/{pid}/listings/generate")
    assert generated.status_code == 201, generated.text
    draft = generated.json()
    assert draft["nickname"] == "A37313-TOR-BAY617"
    assert draft["status"] == "draft"
    assert draft["amenities"] == ["Kitchen"]
    assert draft["check_in_features"] == ["Self check-in"]

    changed = client.patch(f"/listing-drafts/{draft['id']}", json={
        "title": "Bright apartment in Toronto", "description": "A comfortable apartment in Toronto.",
    })
    assert changed.status_code == 200
    assert changed.json()["title"] == "Bright apartment in Toronto"

    uploaded = client.post(
        f"/listing-drafts/{draft['id']}/photos",
        files={"file": ("room.png", _png(), "image/png")},
        data={"caption": "Living room"},
    )
    assert uploaded.status_code == 201, uploaded.text
    assert len(uploaded.json()["photos"]) == 1
    assert uploaded.json()["photos"][0]["is_cover"] is True
    assert uploaded.json()["photos"][0]["url"].startswith("https://api.example.com/media/")

    linked = client.post(f"/listing-drafts/{draft['id']}/photos/link", json={
        "url": "https://drive.google.com/uc?export=view&id=example",
        "source_type": "google_drive", "caption": "Exterior",
    })
    assert linked.status_code == 201, linked.text
    assert len(linked.json()["photos"]) == 2

    approved = client.post(f"/listing-drafts/{draft['id']}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_by"] == "api@local"

    listing = client.get(f"/listing-drafts/{draft['id']}")
    assert listing.status_code == 200
    assert len(client.get(f"/properties/{pid}/listings").json()) == 1


def test_listing_photo_delete_and_guest_creation_guard(client):
    prop = client.post("/properties", json=PROPERTY).json()
    draft = client.post(f"/properties/{prop['id']}/listings/generate").json()
    photo = client.post(
        f"/listing-drafts/{draft['id']}/photos",
        files={"file": ("room.png", _png(), "image/png")},
    ).json()["photos"][0]
    removed = client.delete(f"/listing-drafts/{draft['id']}/photos/{photo['id']}")
    assert removed.status_code == 200
    assert removed.json()["photos"] == []
    # Guesty create is intentionally unavailable until the draft is approved and a nightly rate is set.
    assert client.post(f"/listing-drafts/{draft['id']}/publish").status_code == 409


def test_guesty_create_is_unlisted_and_go_live_is_separate(client, monkeypatch):
    prop = client.post("/properties", json=PROPERTY).json()
    draft = client.post(f"/properties/{prop['id']}/listings/generate").json()
    draft = client.patch(f"/listing-drafts/{draft['id']}", json={
        "title": "Bright apartment", "description": "A comfortable place in Toronto.",
    }).json()
    client.post(f"/listing-drafts/{draft['id']}/photos", files={
        "file": ("room.png", _png(), "image/png"),
    })
    client.patch(f"/listing-drafts/{draft['id']}", json={
        "nightly_rate": 150.0, "currency": "CAD", "timezone": "America/Toronto",
    })
    client.post(f"/listing-drafts/{draft['id']}/approve")
    monkeypatch.setattr(guesty, "create_listing", lambda payload: {
        "_id": "guest-123", "isListed": payload["isListed"], "payload": payload,
    })
    monkeypatch.setattr(guesty, "update_listing", lambda listing_id, payload: {"_id": listing_id, **payload})
    monkeypatch.setattr(guesty, "set_listed", lambda listing_id, listed: {"_id": listing_id, "isListed": listed})

    created = client.post(f"/listing-drafts/{draft['id']}/publish")
    assert created.status_code == 200, created.text
    assert created.json()["status"] == "guesty_created"
    assert created.json()["guesty_listing_id"] == "guest-123"

    onboarding = client.get(f"/properties/{prop['id']}/onboarding").json()
    listing_step = next(x for x in onboarding["steps"] if x["key"] == "listing_build")
    assert listing_step["status"] == "done"

    from app.routers import listings as listings_router
    monkeypatch.setattr(settings, "listing_notification_email", "angel-host@example.com")
    monkeypatch.setattr(listings_router, "send_email", lambda *args, **kwargs: None)
    notified = client.post(f"/listing-drafts/{draft['id']}/notify-angel-host")
    assert notified.status_code == 200, notified.text
    onboarding = client.get(f"/properties/{prop['id']}/onboarding").json()
    optimization_step = next(x for x in onboarding["steps"] if x["key"] == "listing_optimization")
    assert optimization_step["status"] == "done"

    # The onboarding checklist remains the final gate before making a listing visible to guests.
    blocked = client.post(f"/listing-drafts/{draft['id']}/go-live")
    assert blocked.status_code == 409
    for step in onboarding["steps"]:
        if step["key"] not in ("go_live", "listing_build", "listing_optimization"):
            client.patch(f"/properties/{prop['id']}/onboarding/{step['key']}", json={"status": "done"})

    live = client.post(f"/listing-drafts/{draft['id']}/go-live")
    assert live.status_code == 200, live.text
    assert live.json()["status"] == "published"


def test_ai_amenity_hallucination_falls_back_to_grounded_template(monkeypatch):
    from app.models import Property
    from app.services import listing_builder

    class FakeLLM:
        def complete_json(self, system, user):
            return {
                "title": "Luxury villa with swimming pool",
                "nickname": "wrong-name",
                "summary": "A villa with a pool.",
                "description": "Enjoy the private swimming pool.",
                "property_type": "Villa",
                "location": {}, "accommodation": {}, "amenities": ["Swimming pool"],
                "check_in_features": [], "missing_information": [],
            }

    prop = Property(code="GOA-9", name="Sea House", property_type="Villa", bedrooms=2,
                    bathrooms=1, beds=2, max_guests=4, has_kitchen=True, self_checkin=False,
                    city="Goa", country="India")
    monkeypatch.setattr(listing_builder, "get_llm", lambda: FakeLLM())
    result = listing_builder.generate_listing_draft(prop)
    assert result["generation_method"] == "template_fallback"
    assert result["ai_used"] is False
    assert "swimming pool" not in result["description"].lower()
