"""Order rules mapped to the challenge's call scenarios (CSxx)."""
import uuid

import pytest
from fastapi.testclient import TestClient

from backend import config
from backend import orders as O
from backend.db import tx
from backend.main import app

client = TestClient(app)
H = {"X-Tool-Secret": config.TOOL_SECRET}


def products():
    with tx() as cur:
        cur.execute("SELECT * FROM Product_Master")
        return {p["SKU_ID"]: p for p in cur.fetchall()}


# ------------------------------------------------------------ pure rules

def test_resolve_exact_and_sized():
    P = products()
    assert [p["SKU_ID"] for p in O.resolve_product("P001", P)] == ["P001"]
    assert [p["SKU_ID"] for p in O.resolve_product("Parachute 500ml", P)] == ["P001"]
    assert [p["SKU_ID"] for p in O.resolve_product("saffola gold 5 litre", P)] == ["P007"]
    assert [p["SKU_ID"] for p in O.resolve_product("set wet gel", P)] == ["P014"]


def test_cs12_parachute_small_bottle_is_ambiguous():
    P = products()
    assert len(O.resolve_product("Parachute small bottle", P)) > 1


def test_nonexistent_size_matches_nothing():
    assert O.resolve_product("Parachute 750 ml", products()) == []


def test_cs07_box_is_never_guessed():
    units, why = O.to_units(2, "box", products()["P001"])
    assert units is None and "box" in why


def test_dozen_and_litres():
    P = products()
    assert O.to_units(2, "dozen", P["P001"]) == (24, None)
    assert O.to_units(10, "litre", P["P006"]) == (10, None)   # README: 10 L = 10 x 1 L packs
    assert O.to_units(10, "litre", P["P007"]) == (2, None)    # 5 L packs
    assert O.to_units(7, "litre", P["P007"])[0] is None       # doesn't divide
    assert O.to_units(2, "litre", P["P009"])[0] is None       # oats sold by weight


def test_cart_hash_changes_with_quantity():
    a = O.cart_hash([{"SKU_ID": "P001", "Quantity_Units": 10}])
    b = O.cart_hash([{"SKU_ID": "P001", "Quantity_Units": 15}])
    assert a != b


# ------------------------------------------------------------ end-to-end via API

@pytest.fixture
def call():
    """A verified call for R003 (distributor D001). Restores any inventory it used."""
    cid = f"pytest-{uuid.uuid4().hex[:12]}"
    with tx() as cur:
        cur.execute("SELECT SKU_ID, Available_Stock_Units, Stock_Status FROM Distributor_Inventory "
                    "WHERE Distributor_ID='D001'")
        snapshot = cur.fetchall()
    post("verify_identity", cid, is_correct_person=True)
    yield cid
    with tx() as cur:
        for s in snapshot:
            cur.execute("UPDATE Distributor_Inventory SET Available_Stock_Units=%s, Stock_Status=%s "
                        "WHERE Distributor_ID='D001' AND SKU_ID=%s",
                        (s["Available_Stock_Units"], s["Stock_Status"], s["SKU_ID"]))
        cur.execute("UPDATE Retailer_Preferences SET Do_Not_Call_Flag='No' WHERE Retailer_ID='R003'")
        for t in ("Order_Lines WHERE Order_ID IN (SELECT Order_ID FROM Orders WHERE Call_ID=%s)",
                  "Orders WHERE Call_ID=%s", "Callbacks WHERE Call_ID=%s", "Complaints WHERE Call_ID=%s",
                  "Escalations WHERE Call_ID=%s", "DNC_Requests WHERE Call_ID=%s",
                  "Market_Insights WHERE Call_ID=%s", "Tool_Call_Log WHERE Call_ID=%s",
                  "Calls WHERE Call_ID=%s"):
            cur.execute("DELETE FROM " + t, (cid,))


def post(tool, cid, retailer="R003", **kw):
    return client.post(f"/tools/{tool}", headers=H,
                       json={"interaction_id": cid, "retailer_id": retailer, **kw}).json()


def test_order_tools_refused_before_verification():
    cid = f"pytest-{uuid.uuid4().hex[:12]}"
    try:
        r = post("set_item", cid, product="P001", quantity=5, unit="piece")
        assert r["ok"] is False and "verify" in r["message"].lower()
    finally:
        with tx() as cur:
            cur.execute("DELETE FROM Tool_Call_Log WHERE Call_ID=%s", (cid,))
            cur.execute("DELETE FROM Calls WHERE Call_ID=%s", (cid,))


def test_cs01_cs04_full_order_with_midway_change(call):
    assert post("set_item", call, product="Parachute 500 ml", quantity=10, unit="piece")["ok"]
    assert post("set_item", call, product="P001", quantity=15, unit="pieces")["ok"]  # CS04
    rb = post("read_back", call)
    assert "15 piece Parachute Coconut Oil 500 ml" in rb["say"] and rb["total_inr"] == 15 * 176
    r = post("confirm_order", call)
    assert r["ok"] and r["order_value_inr"] == 15 * 176
    with tx() as cur:
        cur.execute("SELECT Quantity_Units FROM Order_Lines WHERE Order_ID=%s", (r["order_id"],))
        assert cur.fetchone()["Quantity_Units"] == 15
        cur.execute("SELECT Order_JSON FROM Orders WHERE Order_ID=%s", (r["order_id"],))
        assert '"distributor_id": "D001"' in cur.fetchone()["Order_JSON"]


def test_cs17_change_after_readback_blocks_confirm(call):
    post("set_item", call, product="P001", quantity=5, unit="piece")
    post("read_back", call)
    post("set_item", call, product="P001", quantity=6, unit="piece")
    assert post("confirm_order", call)["ok"] is False
    post("read_back", call)
    assert post("confirm_order", call)["ok"] is True


def test_confirm_without_readback_refused(call):
    post("set_item", call, product="P001", quantity=5, unit="piece")
    assert post("confirm_order", call)["ok"] is False


def test_cs13_more_than_stock_refused(call):
    post("set_item", call, product="P001", quantity=20, unit="piece")
    r = post("set_item", call, product="P001", quantity=500, unit="piece")
    assert r["ok"] is False and r["available"] < 500 and r["say"].startswith("NOT updated")
    assert "20 piece" in post("read_back", call)["say"]  # previous quantity kept


def test_cs03_out_of_stock_offers_alternative(call):
    r = post("set_item", call, product="Livon Serum 100 ml", quantity=2, unit="piece")  # D001 has 0
    assert r["out_of_stock"] is True and r["alternative"]["sku_id"] == "P013"


def test_cs07_box_needs_clarification(call):
    r = post("set_item", call, product="P001", quantity=2, unit="box")
    assert r["ok"] is False and r["needs_clarification"]


def test_cs12_ambiguous_product(call):
    r = post("set_item", call, product="Parachute small bottle", quantity=5, unit="piece")
    assert r["needs_clarification"] and len(r["options"]) > 1


def test_inventory_decremented_and_status_updated(call):
    with tx() as cur:
        cur.execute("SELECT Available_Stock_Units n FROM Distributor_Inventory "
                    "WHERE Distributor_ID='D001' AND SKU_ID='P006'")
        before = cur.fetchone()["n"]  # 13, Low stock
    post("set_item", call, product="P006", quantity=before, unit="piece")
    post("read_back", call)
    assert post("confirm_order", call)["ok"]
    with tx() as cur:
        cur.execute("SELECT Available_Stock_Units n, Stock_Status s FROM Distributor_Inventory "
                    "WHERE Distributor_ID='D001' AND SKU_ID='P006'")
        assert cur.fetchone() == {"n": 0, "s": "Out of stock"}


def test_cs02_callback_and_cs16_dnc(call):
    assert post("log_callback", call, when="after 5 PM", reason="busy")["ok"]
    assert post("mark_dnc", call, note="asked not to be called")["ok"]
    with tx() as cur:
        cur.execute("SELECT Do_Not_Call_Flag f FROM Retailer_Preferences WHERE Retailer_ID='R003'")
        assert cur.fetchone()["f"] == "Yes"
        cur.execute("SELECT Outcome FROM Calls WHERE Call_ID=%s", (call,))
        assert cur.fetchone()["Outcome"] == "dnc"


def test_cs06_complaint_escalates(call):
    r = post("log_complaint", call, category="wrong_quantity",
             description="Last order came with 6 instead of 12 Parachute 500 ml")
    assert r["ok"]
    with tx() as cur:
        cur.execute("SELECT COUNT(*) n FROM Escalations WHERE Call_ID=%s", (call,))
        assert cur.fetchone()["n"] == 1


def test_brief_is_compact(call):
    b = post("get_brief", call)
    assert b["ok"] and "reorder_items" in b
    # The say line alone must carry the data (Sarvam template passes only @say).
    for item in b["reorder_items"]:
        assert item["product"] in b["say"] and f'last order {item["last_order"]}' in b["say"]


def test_every_response_has_say(call):
    for tool, kw in [("get_brief", {}), ("set_item", {"product": "box", "quantity": 1}),
                     ("read_back", {}), ("confirm_order", {})]:
        assert post(tool, call, **kw).get("say"), tool


def test_product_info_prices_and_sizes(call):
    r = post("product_info", call, query="Saffola Oats")
    assert r["ok"] and "Rs 152" in r["say"] and "Rs 280" in r["say"]   # 500 g and 1 kg
    assert "MRP" in r["say"]
    r = post("product_info", call, query="Livon Serum 100 ml")
    assert "out of stock" in r["say"]                                   # D001 has 0
    assert "available with the distributor" in post("product_info", call, query="Parachute 500 ml")["say"]
    assert post("product_info", call, query="iPhone")["ok"] is False
