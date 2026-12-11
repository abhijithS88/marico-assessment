"""Demo console API: call planner, live call state, static frontend.

Everything here is for the operator's own browser on this laptop. Requests that
came through the public tunnel (ngrok adds X-Forwarded-For) are refused, so the
retailer list and the Sarvam session proxy are not exposed to the internet.
"""
import datetime
import json
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from . import config
from .brief import build_brief
from .db import tx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "frontend", "dist")


def local_only(request: Request):
    host = request.client.host if request.client else ""
    if request.headers.get("x-forwarded-for") or host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(status_code=403, detail="console is only available locally")


router = APIRouter(dependencies=[Depends(local_only)])


@router.get("/")
def index():
    return FileResponse(os.path.join(DIST, "index.html"))


@router.get("/app.js")
def app_js():
    return FileResponse(os.path.join(DIST, "app.js"), media_type="text/javascript")


@router.get("/api/config")
def console_config():
    # IDs only (they identify the agent); the API key stays server-side in the proxy.
    return {"org_id": config.SARVAM_ORG_ID, "workspace_id": config.SARVAM_WORKSPACE_ID,
            "app_id": config.SARVAM_APP_ID, "configured": bool(config.SARVAM_APP_ID)}


def _in_window(window: str, now: datetime.time) -> bool:
    try:
        a, b = window.split("-")
        return datetime.time.fromisoformat(a) <= now < datetime.time.fromisoformat(b)
    except ValueError:
        return False


@router.get("/api/plan")
def call_plan():
    """Today's call list. Business logic for WHEN to call:
    - never: do-not-call retailers, or anyone already ordered today
    - priority: open callback requests > overdue replenishment value > rest
    - timing: retailer's preferred calling window (flagged, not enforced, for the demo)
    """
    now = datetime.datetime.now()
    with tx() as cur:
        cur.execute("""
            SELECT r.Retailer_ID, r.Retailer_Name, r.City, r.Preferred_Language, r.Retailer_Segment,
                   r.Distributor_ID, p.Preferred_Calling_Window, p.Purchase_Frequency_Days,
                   p.Typical_Order_Value_INR, p.Do_Not_Call_Flag, p.Cross_Sell_Opportunity
            FROM Retailer_Master r JOIN Retailer_Preferences p USING (Retailer_ID)""")
        retailers = cur.fetchall()
        cur.execute("""SELECT h.Retailer_ID,
                         SUM(h.Days_Since_Last_Order >= 0.75 * p.Purchase_Frequency_Days) due_skus,
                         MAX(h.Days_Since_Last_Order / p.Purchase_Frequency_Days) max_overdue
                       FROM Purchase_History h JOIN Retailer_Preferences p USING (Retailer_ID)
                       GROUP BY h.Retailer_ID""")
        due = {r["Retailer_ID"]: r for r in cur.fetchall()}
        cur.execute("SELECT Retailer_ID, Requested_Text FROM Callbacks WHERE Status='Open'")
        callbacks = {r["Retailer_ID"]: r["Requested_Text"] for r in cur.fetchall()}
        cur.execute("SELECT DISTINCT Retailer_ID FROM Orders WHERE DATE(Created_At)=CURDATE()")
        ordered_today = {r["Retailer_ID"] for r in cur.fetchall()}
        cur.execute("SELECT Retailer_ID, COUNT(*) n FROM Complaints WHERE Status='Open' GROUP BY Retailer_ID")
        complaints = {r["Retailer_ID"]: r["n"] for r in cur.fetchall()}

    rows = []
    for r in retailers:
        rid = r["Retailer_ID"]
        d = due.get(rid, {})
        if r["Do_Not_Call_Flag"] == "Yes":
            status, reason = "skip", "Do-not-call"
        elif rid in ordered_today:
            status, reason = "skip", "Already ordered today"
        elif rid in callbacks:
            status, reason = "priority", f"Callback requested: {callbacks[rid] or 'no time given'}"
        elif (d.get("due_skus") or 0) > 0:
            status, reason = "call", f'{int(d["due_skus"])} products due'
        else:
            status, reason = "later", "Nothing due yet"
        score = ({"priority": 3, "call": 2, "later": 1, "skip": 0}[status] * 1e6
                 + float(d.get("max_overdue") or 0) * 1e3 + float(r["Typical_Order_Value_INR"]) / 100)
        rows.append({
            "retailer_id": rid, "shop_name": r["Retailer_Name"], "city": r["City"],
            "language": r["Preferred_Language"], "segment": r["Retailer_Segment"],
            "window": r["Preferred_Calling_Window"],
            "in_window": _in_window(r["Preferred_Calling_Window"], now.time()),
            "typical_order_inr": r["Typical_Order_Value_INR"], "status": status, "reason": reason,
            "open_complaints": complaints.get(rid, 0), "score": score,
        })
    rows.sort(key=lambda x: -x["score"])
    return {"generated_at": now.isoformat(timespec="seconds"), "retailers": rows}


@router.get("/api/retailers/{retailer_id}/preview")
def preview(retailer_id: str):
    """What the agent will see after verification, for the operator's side panel."""
    with tx() as cur:
        cur.execute("SELECT * FROM Retailer_Master WHERE Retailer_ID=%s", (retailer_id,))
        retailer = cur.fetchone()
        if not retailer:
            raise HTTPException(404)
        cur.execute("SELECT * FROM Retailer_Preferences WHERE Retailer_ID=%s", (retailer_id,))
        prefs = cur.fetchone()
        cur.execute("SELECT * FROM Purchase_History WHERE Retailer_ID=%s", (retailer_id,))
        history = cur.fetchall()
        cur.execute("SELECT * FROM Product_Master")
        products = {p["SKU_ID"]: p for p in cur.fetchall()}
        cur.execute("SELECT SKU_ID, Available_Stock_Units FROM Distributor_Inventory WHERE Distributor_ID=%s",
                    (retailer["Distributor_ID"],))
        stock = {s["SKU_ID"]: s["Available_Stock_Units"] for s in cur.fetchall()}
    b = build_brief(retailer, prefs, history, products, stock, config.LOW_STOCK_MAX)
    b["distributor_id"] = retailer["Distributor_ID"]
    b["cross_sell_label"] = prefs["Cross_Sell_Opportunity"]
    return json.loads(json.dumps(b, default=str))


@router.get("/api/calls/{call_id:path}/state")
def call_state(call_id: str):
    """Live view of a call for the console: cart, outcome, order, side records, tool log."""
    with tx() as cur:
        cur.execute("SELECT Call_ID, Retailer_ID, Status, Outcome, Identity_Verified, "
                    "Readback_At FROM Calls WHERE Call_ID=%s", (call_id,))
        call = cur.fetchone()
        cur.execute("""SELECT c.SKU_ID, CONCAT(p.Product_Name,' ',p.Pack_Size) product, c.Quantity_Units qty,
                              p.Distributor_Billing_Price_INR price
                       FROM Cart_Items c JOIN Product_Master p USING (SKU_ID)
                       WHERE c.Call_ID=%s ORDER BY c.SKU_ID""", (call_id,))
        cart = cur.fetchall()
        cur.execute("SELECT Order_JSON FROM Orders WHERE Call_ID=%s", (call_id,))
        o = cur.fetchone()
        side = {}
        for t, cols in (("Callbacks", "Requested_Text, Reason"), ("Complaints", "Category, Description"),
                        ("Escalations", "Reason"), ("Market_Insights", "Insight_Type, Brand, Details"),
                        ("DNC_Requests", "Note")):
            cur.execute(f"SELECT {cols} FROM {t} WHERE Call_ID=%s", (call_id,))
            side[t] = cur.fetchall()
        cur.execute("SELECT Endpoint, Request, Response, Created_At FROM Tool_Call_Log "
                    "WHERE Call_ID=%s ORDER BY Log_ID", (call_id,))
        tools = cur.fetchall()
    return json.loads(json.dumps({
        "call": call,
        "cart": [{**c, "line": float(c["price"]) * c["qty"]} for c in cart],
        "order": json.loads(o["Order_JSON"]) if o else None,
        "records": side,
        "tool_calls": [{"tool": t["Endpoint"], "at": t["Created_At"],
                        "request": json.loads(t["Request"] or "null"),
                        "response": json.loads(t["Response"] or "null")} for t in tools],
    }, default=str))
