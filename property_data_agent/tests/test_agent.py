"""Tests run without any API key — a fake LLM returns canned extractions."""
import pytest

from app.agent import PropertyDataCollectionAgent
from app.guesty_mapper import to_guesty_listing
from app.models import SessionStatus
from app.store import SessionStore


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)

    def complete_json(self, system, user):
        return {"fields": self.replies.pop(0)}

    def complete_text(self, system, user):
        raise RuntimeError("use template")  # force template replies


FULL = [
    {"property_name": "Sea Breeze", "property_type": "Villa", "bedrooms": 3, "bathrooms": 2.5,
     "beds": 4, "max_guests": 8, "street": "12 Beach Rd", "city": "Goa", "state": "Goa",
     "postal_code": "403001", "country": "India"},
    {"owner_email": "Ravi@Example.com", "owner_phone": "+91 98765 43210",
     "amenities": ["pool", "wifi"], "check_in_time": "3pm", "check_out_time": "11 am",
     "smoking_allowed": "no", "pets_allowed": "yes", "parties_allowed": False},
    {"amenities": ["kitchen", "AC"], "checkin_method": "lockbox",
     "access_instructions": "Lockbox at the gate.", "wifi_network": "SeaBreeze", "wifi_password": "x1",
     "parking_available": True},
    {"parking_instructions": "Driveway, 2 cars", "smoke_detector": True, "co_detector": True,
     "fire_extinguisher": True, "first_aid_kit": "yes", "cleaning_provider": "our team",
     "linens_provided": True, "photo_urls": ["https://drive.google.com/folder/abc"]},
]


@pytest.fixture
def agent(tmp_path):
    return PropertyDataCollectionAgent(SessionStore(str(tmp_path / "t.db")), FakeLLM(FULL))


def test_full_flow(agent):
    r = agent.start("P-1", owner_name="Ravi", prefill={"owner_name": "Ravi Kumar"})
    assert r.status == SessionStatus.COLLECTING
    assert "Ravi" in r.reply_to_owner and "1." in r.reply_to_owner

    for msg in ["m1", "m2", "m3"]:
        r = agent.handle_owner_message(r.session_id, msg)
        assert r.status == SessionStatus.COLLECTING

    r = agent.handle_owner_message(r.session_id, "m4")
    assert r.status == SessionStatus.READY_FOR_REVIEW
    assert r.percent_complete == 100

    data = agent.export(r.session_id)
    assert data["house_rules"]["check_in_time"] == "15:00"
    assert data["owner_contact"]["owner_email"] == "ravi@example.com"
    assert data["property_basics"]["property_type"] == "villa"
    assert data["amenities"]["amenities"] == ["pool", "wifi", "kitchen", "AC"]  # accumulated

    payload = to_guesty_listing(data)
    assert payload["accommodates"] == 8
    assert payload["defaultCheckInTime"] == "15:00"
    assert "Free parking on premises" in payload["amenities"]

    assert agent.approve(r.session_id).status == SessionStatus.APPROVED


def test_invalid_values_are_rejected_and_reasked(tmp_path):
    llm = FakeLLM([{"owner_email": "not-an-email", "bedrooms": -2, "property_type": "castle"}])
    a = PropertyDataCollectionAgent(SessionStore(str(tmp_path / "t.db")), llm)
    r = a.start("P-2")
    r = a.handle_owner_message(r.session_id, "x")
    assert set(r.rejected) == {"owner_email", "bedrooms", "property_type"}
    assert "need another look" in r.reply_to_owner


def test_parking_instructions_only_required_when_parking(tmp_path):
    llm = FakeLLM([{"parking_available": "no"}])
    a = PropertyDataCollectionAgent(SessionStore(str(tmp_path / "t.db")), llm)
    r = a.start("P-3")
    a.handle_owner_message(r.session_id, "no parking")
    parking = next(s for s in a.status(r.session_id).sections if s.key == "parking")
    assert parking.complete


def test_conflict_between_intake_and_owner(tmp_path):
    llm = FakeLLM([{"bedrooms": 4}])
    a = PropertyDataCollectionAgent(SessionStore(str(tmp_path / "t.db")), llm)
    r = a.start("P-4", prefill={"bedrooms": 3})
    a.handle_owner_message(r.session_id, "4 bedrooms")
    st = a.status(r.session_id)
    assert st.conflicts == {"bedrooms": [3, 4]}
    st = a.ops_update(r.session_id, {"bedrooms": 4})
    assert st.conflicts == {}


def test_approve_blocked_while_missing(agent):
    r = agent.start("P-5")
    with pytest.raises(ValueError):
        agent.approve(r.session_id)


def test_works_without_llm(tmp_path):
    a = PropertyDataCollectionAgent(SessionStore(str(tmp_path / "t.db")), llm=None)
    r = a.start("P-6")
    r = a.handle_owner_message(r.session_id, "hello")
    assert r.accepted == {}
    st = a.ops_update(r.session_id, {"bedrooms": "2"})
    assert "bedrooms" in next(s for s in st.sections if s.key == "property_basics").filled
