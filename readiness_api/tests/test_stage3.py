
"""Reports, vendor scorecards and the owner's progress link."""
import csv
import io
from datetime import datetime, timezone

from app.config import settings
from tests.test_accounts import login
from tests.test_stage2 import _ordered


def _finished(client):
    """One property taken all the way: inspected, ordered at the vendor's own price, delivered and installed."""
    pid, pr, token = _ordered(client)

    view = client.get(f"/vendor/r/{token}/data").json()
    prices = {
        str(l["id"]): l["unit_price"] * 0.9
        for l in view["lines"]
    }  # 10% under the catalog

    client.post(
        f"/vendor/r/{token}/accept",
        json={
            "line_ids": [l["id"] for l in view["lines"]],
            "prices": prices,
        },
    )

    client.post(
        f"/purchase-requests/{pr['id']}/approve",
        json={},
    )

    # Follow the required order lifecycle.
    client.post(
        f"/vendor/r/{token}/status",
        json={"status": "dispatched"},
    )
    client.post(
        f"/vendor/r/{token}/status",
        json={"status": "delivered"},
    )

    pr = client.post(
        f"/purchase-requests/{pr['id']}/status",
        json={"status": "installed", "actor": "Anu"},
    ).json()

    return pid, pr


def test_reports_and_vendor_scorecards(client, sent, monkeypatch):
    monkeypatch.setattr(settings, "pricing_mode", "first_accept")

    pid, pr = _finished(client)
    assert pr["status"] == "installed"

    paid = pr["quoted_total"]

    s = client.get("/reports/summary").json()

    assert s["orders"] == 1
    assert s["spent"] == paid
    assert s["saved"] == round(
        s["catalog_value"] - paid,
        2,
    )
    assert s["saved"] > 0

    assert s["by_month"][-1] == {
        "month": f"{datetime.now(timezone.utc):%Y-%m}",
        "spent": paid,
    }
    assert len(s["by_month"]) == 12

    assert s["by_property"][0]["name"] == "Sea Breeze"
    assert s["by_category"]

    assert s["days_to_ready"]["count"] == 1
    assert s["days_to_ready"]["median"] is not None
    assert s["stages"]["ready"] == 1

    vendors = client.get("/reports/vendors").json()
    v = next(
        x for x in vendors
        if x["name"] == "Goa Home Supplies"
    )

    assert (
        v["asked"],
        v["replied"],
        v["won"],
        v["reply_rate"],
    ) == (1, 1, 1, 1.0)

    assert v["spent"] == paid
    assert abs(v["vs_catalog"] + 0.1) < 0.01  # 10% cheaper

    assert v["median_reply_hours"] is not None
    assert v["median_delivery_days"] is not None

    assert all(
        x["name"] != "Online (Amazon / Flipkart)"
        for x in vendors
    )

    rows = list(
        csv.DictReader(
            io.StringIO(
                client.get("/reports/purchases.csv").text
            )
        )
    )

    assert rows
    assert rows[0]["Supplier"] == "Goa Home Supplies"
    assert rows[0]["Request"] == pr["number"]

    assert round(
        sum(float(r["Total"]) for r in rows),
        2,
    ) == paid

    admin = login("admin@example.com", "admin-pass-123")

    admin.post(
        "/users",
        json={
            "name": "Anu",
            "email": "anu@example.com",
            "password": "inspect-123",
            "role": "inspector",
        },
    )

    assert (
        login("anu@example.com", "inspect-123")
        .get("/reports/summary")
        .status_code
        == 403
    )


def test_owner_link(client, sent, monkeypatch):
    monkeypatch.setattr(settings, "pricing_mode", "first_accept")

    pid, pr, token = _ordered(client)

    assert client.get(
        f"/properties/{pid}"
    ).json()["owner_link"] is None

    r = client.post(
        f"/properties/{pid}/owner-link",
        json={"send_email": True},
    ).json()

    assert r["error"] == "Add the owner's email in Details first."
    assert not r["emailed"]

    link = r["link"]

    assert link.startswith("https://api.example.com/owner/p/")

    assert client.post(
        f"/properties/{pid}/owner-link",
        json={},
    ).json()["link"] == link  # same link again

    assert client.get(
        f"/properties/{pid}"
    ).json()["owner_link"] == link

    path = link.replace(
        "https://api.example.com",
        "",
    )

    from fastapi.testclient import TestClient
    from app.main import app

    anyone = TestClient(app)  # no login needed

    assert "Property progress" in anyone.get(path).text

    d = anyone.get(path + "/data").json()

    assert d["name"] == "Sea Breeze"
    assert d["stage"] == "purchasing"
    assert d["steps"][d["step"]]["label"] == "Buying"

    assert d["needs"]
    assert d["needs"][0]["status"] == "Getting prices"

    # Owners don't see who we buy from.
    assert "goa home supplies" not in str(d).lower()

    client.patch(
        f"/properties/{pid}",
        json={
            "owner_email": "owner@example.com",
            "owner_name": "Meera",
        },
    )

    import app.routers.properties as props

    box = []
    monkeypatch.setattr(
        props,
        "send_email",
        lambda to, subject, body: box.append((to, body)),
    )

    assert client.post(
        f"/properties/{pid}/owner-link",
        json={"send_email": True},
    ).json()["emailed"]

    assert box[0][0] == "owner@example.com"
    assert link in box[0][1]

    client.delete(f"/properties/{pid}/owner-link")

    assert anyone.get(path + "/data").status_code == 404

    assert client.get(
        f"/properties/{pid}"
    ).json()["owner_link"] is None
