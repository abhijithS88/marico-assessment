"""API tests against the real local MySQL. Test calls use a 'pytest-' prefix
and are deleted afterwards, so these are safe to run on the dev database."""
import uuid

import pytest
from fastapi.testclient import TestClient

from backend import config
from backend.db import tx
from backend.main import app

client = TestClient(app)
H = {"X-Tool-Secret": config.TOOL_SECRET}


@pytest.fixture
def call_id():
    cid = f"pytest-{uuid.uuid4().hex[:12]}"
    yield cid
    with tx() as cur:
        cur.execute("DELETE FROM Tool_Call_Log WHERE Call_ID=%s", (cid,))
        cur.execute("DELETE FROM Calls WHERE Call_ID=%s", (cid,))


def test_health_sees_all_retailers():
    assert client.get("/health").json() == {"ok": True, "retailers": 100}


def test_secret_required():
    if not config.TOOL_SECRET:
        pytest.skip("no TOOL_SECRET configured")
    r = client.post("/tools/get_brief", json={"interaction_id": "x", "retailer_id": "R003"})
    assert r.status_code == 401


def test_brief_refused_before_identity_verified(call_id):
    r = client.post("/tools/get_brief", headers=H,
                    json={"interaction_id": call_id, "retailer_id": "R003"}).json()
    assert r["ok"] is False and "reorder_items" not in r


def test_wrong_person_gets_no_data(call_id):
    r = client.post("/tools/verify_identity", headers=H,
                    json={"interaction_id": call_id, "retailer_id": "R003",
                          "is_correct_person": False}).json()
    assert r["verified"] is False
    r = client.post("/tools/get_brief", headers=H,
                    json={"interaction_id": call_id, "retailer_id": "R003"}).json()
    assert r["ok"] is False and "reorder_items" not in r


def test_verified_brief_for_r003(call_id):
    body = {"Interaction ID": call_id, "retailer_id": "R003"}  # platform-style key
    assert client.post("/tools/verify_identity", headers=H,
                       json={**body, "is_correct_person": True}).json()["verified"]
    b = client.post("/tools/get_brief", headers=H, json=body).json()
    assert b["ok"] and b["shop_name"] == "Friends Provisions"
    assert 1 <= len(b["reorder_items"]) <= 4
    for item in b["reorder_items"]:
        assert item["suggest"] >= 0


def test_dnc_retailer_blocked(call_id):
    r = client.post("/tools/verify_identity", headers=H,
                    json={"interaction_id": call_id, "retailer_id": "R001",
                          "is_correct_person": True}).json()
    assert r["do_not_call"] is True
    r = client.post("/tools/get_brief", headers=H,
                    json={"interaction_id": call_id, "retailer_id": "R001"}).json()
    assert r["ok"] is False


def test_call_cannot_switch_retailer(call_id):
    client.post("/tools/verify_identity", headers=H,
                json={"interaction_id": call_id, "retailer_id": "R003", "is_correct_person": True})
    r = client.post("/tools/get_brief", headers=H,
                    json={"interaction_id": call_id, "retailer_id": "R004"}).json()
    assert r["ok"] is False


def test_call_end_closes_call(call_id):
    client.post("/tools/verify_identity", headers=H,
                json={"interaction_id": call_id, "retailer_id": "R003", "is_correct_person": True})
    r = client.post("/hooks/call_end", headers=H,
                    json={"interaction_id": call_id, "anything": {"nested": 1}}).json()
    assert r["matched_call"] is True
    with tx() as cur:
        cur.execute("SELECT Status, Outcome FROM Calls WHERE Call_ID=%s", (call_id,))
        assert cur.fetchone() == {"Status": "ended", "Outcome": "no_order"}
