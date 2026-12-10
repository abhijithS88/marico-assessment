"""Agent backend: the voice platform's API tools and hooks call these endpoints.

Every business rule lives here, not in the LLM prompt. Each endpoint returns
200 with {"ok": false, "message": ...} for rule violations, so the agent gets a
sentence it can act on instead of a generic tool failure.
"""
import datetime
import hmac
import json
import logging
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from . import config
from .brief import build_brief
from .db import tx
from .console import local_only, router as console_router

log = logging.getLogger("marico")
app = FastAPI(title="Marico telecalling agent backend")


# ---------------------------------------------------------------- plumbing

def require_secret(request: Request):
    if not config.TOOL_SECRET:
        return
    got = request.headers.get("x-tool-secret") or request.query_params.get("key") or ""
    if not hmac.compare_digest(got, config.TOOL_SECRET):
        raise HTTPException(status_code=401, detail="bad tool secret")


# The platform's exact field names aren't confirmed yet, so accept common spellings.
CALL_ID_KEYS = ("interaction_id", "interactionid", "call_id", "callid", "session_id")
RETAILER_KEYS = ("retailer_id", "retailerid")


def _find(body: Any, keys: tuple[str, ...]) -> str | None:
    """Case/space-insensitive key lookup, searching nested dicts too."""
    if isinstance(body, dict):
        for k, v in body.items():
            norm = k.lower().replace(" ", "_").replace("-", "_")
            if (norm in keys or norm.replace("_", "") in keys) and isinstance(v, (str, int)) and v != "":
                return str(v)
        for v in body.values():
            found = _find(v, keys)
            if found:
                return found
    return None


async def read_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        body = {}
    return body if isinstance(body, dict) else {"_raw": body}


def log_call(endpoint: str, call_id: str | None, req: Any, resp: Any, status: int = 200):
    try:
        with tx() as cur:
            cur.execute(
                "INSERT INTO Tool_Call_Log (Endpoint, Call_ID, Request, Response, HTTP_Status)"
                " VALUES (%s,%s,%s,%s,%s)",
                (endpoint, call_id, json.dumps(req, default=str),
                 json.dumps(resp, default=str), status),
            )
    except Exception:  # logging must never break a live call
        log.exception("failed to write Tool_Call_Log")


def reply(endpoint: str, call_id: str | None, body: dict, resp: dict) -> JSONResponse:
    # Every tool response carries one plain sentence in "say". The agent's response
    # template passes only that sentence to the LLM, so it can't skim past a refusal.
    if "say" not in resp and "message" in resp:
        resp = {"say": resp["message"], **resp}
    log_call(endpoint, call_id, body, resp)
    return JSONResponse(resp)


def ensure_call(cur, call_id: str, retailer_id: str) -> dict:
    """Create the Calls row on first contact. A call is pinned to one retailer:
    a later tool request for a different retailer_id is refused."""
    cur.execute("SELECT * FROM Calls WHERE Call_ID=%s", (call_id,))
    row = cur.fetchone()
    if row:
        if row["Retailer_ID"] != retailer_id:
            raise ValueError("retailer mismatch for this call")
        return row
    cur.execute(
        "SELECT r.Distributor_ID, r.Preferred_Language FROM Retailer_Master r WHERE r.Retailer_ID=%s",
        (retailer_id,),
    )
    r = cur.fetchone()
    if not r:
        raise LookupError(f"unknown retailer {retailer_id}")
    cur.execute(
        "INSERT INTO Calls (Call_ID, Retailer_ID, Distributor_ID, Language) VALUES (%s,%s,%s,%s)",
        (call_id, retailer_id, r["Distributor_ID"], r["Preferred_Language"]),
    )
    cur.execute("SELECT * FROM Calls WHERE Call_ID=%s", (call_id,))
    return cur.fetchone()


def call_context(body: dict) -> tuple[str | None, str | None, str | None]:
    """Returns (call_id, retailer_id, error_message)."""
    call_id = _find(body, CALL_ID_KEYS)
    retailer_id = _find(body, RETAILER_KEYS)
    if not call_id or not retailer_id:
        return call_id, retailer_id, "Missing interaction id or retailer id in tool request."
    return call_id, retailer_id.strip().upper(), None


# ---------------------------------------------------------------- endpoints

@app.get("/health")
def health():
    with tx() as cur:
        cur.execute("SELECT COUNT(*) n FROM Retailer_Master")
        n = cur.fetchone()["n"]
    return {"ok": True, "retailers": n}


@app.post("/tools/verify_identity", dependencies=[Depends(require_secret)])
async def verify_identity(request: Request):
    """Agent calls this after asking whether it's speaking to the named shop.
    Nothing about the retailer is disclosed until this succeeds (CS15)."""
    body = await read_body(request)
    call_id, retailer_id, err = call_context(body)
    if err:
        return reply("verify_identity", call_id, body, {"ok": False, "message": err})
    confirmed = str(_find(body, ("is_correct_person", "confirmed", "verified")) or "").lower()
    confirmed = confirmed in ("true", "yes", "1")

    with tx() as cur:
        try:
            call = ensure_call(cur, call_id, retailer_id)
        except (LookupError, ValueError) as e:
            return reply("verify_identity", call_id, body, {"ok": False, "message": str(e)})
        cur.execute("SELECT Do_Not_Call_Flag FROM Retailer_Preferences WHERE Retailer_ID=%s",
                    (retailer_id,))
        dnc = cur.fetchone()["Do_Not_Call_Flag"] == "Yes"
        if not confirmed:
            cur.execute("UPDATE Calls SET Outcome='wrong_person' WHERE Call_ID=%s", (call_id,))
            resp = {"ok": True, "verified": False,
                    "message": "Not the right person. Apologise, do not mention any order "
                               "or purchase details, and end the call politely."}
        elif dnc:
            cur.execute("UPDATE Calls SET Identity_Verified=TRUE, Outcome='dnc' WHERE Call_ID=%s",
                        (call_id,))
            resp = {"ok": True, "verified": True, "do_not_call": True,
                    "message": "This retailer is on the do-not-call list. Apologise for the "
                               "disturbance, do not take an order, and end the call."}
        else:
            cur.execute("UPDATE Calls SET Identity_Verified=TRUE WHERE Call_ID=%s", (call_id,))
            resp = {"ok": True, "verified": True,
                    "message": "Identity confirmed. Call get_brief next."}
    return reply("verify_identity", call_id, body, resp)


@app.post("/tools/get_brief", dependencies=[Depends(require_secret)])
async def get_brief(request: Request):
    body = await read_body(request)
    call_id, retailer_id, err = call_context(body)
    if err:
        return reply("get_brief", call_id, body, {"ok": False, "message": err})

    with tx() as cur:
        try:
            call = ensure_call(cur, call_id, retailer_id)
        except (LookupError, ValueError) as e:
            return reply("get_brief", call_id, body, {"ok": False, "message": str(e)})
        if not call["Identity_Verified"]:
            return reply("get_brief", call_id, body, {
                "ok": False,
                "message": "Identity not verified yet. Confirm you are speaking with the "
                           "shop owner and call verify_identity first."})
        if call["Outcome"] == "dnc":
            return reply("get_brief", call_id, body, {
                "ok": False, "message": "Do-not-call retailer. End the call politely."})

        cur.execute("SELECT * FROM Retailer_Master WHERE Retailer_ID=%s", (retailer_id,))
        retailer = cur.fetchone()
        cur.execute("SELECT * FROM Retailer_Preferences WHERE Retailer_ID=%s", (retailer_id,))
        prefs = cur.fetchone()
        cur.execute("SELECT * FROM Purchase_History WHERE Retailer_ID=%s", (retailer_id,))
        history = cur.fetchall()
        cur.execute("SELECT * FROM Product_Master")
        products = {p["SKU_ID"]: p for p in cur.fetchall()}
        cur.execute("SELECT SKU_ID, Available_Stock_Units FROM Distributor_Inventory "
                    "WHERE Distributor_ID=%s", (retailer["Distributor_ID"],))
        stock = {s["SKU_ID"]: s["Available_Stock_Units"] for s in cur.fetchall()}
        # Open issues the agent should acknowledge before selling.
        cur.execute("SELECT Category, Description, Created_At FROM Complaints "
                    "WHERE Retailer_ID=%s AND Status='Open' ORDER BY Created_At DESC LIMIT 3",
                    (retailer_id,))
        complaints = cur.fetchall()

    brief = build_brief(retailer, prefs, history, products, stock, config.LOW_STOCK_MAX)
    resp = compact_brief(brief, complaints)
    return reply("get_brief", call_id, body, json.loads(json.dumps(resp, default=str)))


def brief_sentence(brief: dict, complaints: list) -> str:
    """The whole brief as plain text, so a single "@say" response template gives the
    agent everything it needs (Sarvam passes only the template text to the LLM)."""
    parts = [f'Shop: {brief["shop_name"]}.']
    if complaints:
        parts.append("OPEN COMPLAINTS (acknowledge first): " +
                     "; ".join(f'{c["Category"]}: {c["Description"]}' for c in complaints) + ".")
    items = []
    for l in brief["focus_items"]:
        t = (f'{l["product"]} (sku {l["sku_id"]}): last order {l["last_order_qty"]}, '
             f'suggest {l["suggested_qty"]}, Rs {l["unit_price_inr"]:g} per {l["unit"]}')
        if l["stock"] == "out_of_stock":
            alt = l.get("alternative")
            t += " - OUT OF STOCK, do not offer" + (f'; offer {alt["product"]} instead' if alt else "")
        elif l.get("stock_note"):
            t += f' - {l["stock_note"]}'
        if l["status"] == "lapsed":
            t += " - not ordered for a long time"
        items.append(t)
    parts.append("Reorder items, in this order: " + "; ".join(items) + ".")
    if brief["other_items"]:
        parts.append("They also buy (no last-order figure to quote): " +
                     ", ".join(l["product"] for l in brief["other_items"]) + ".")
    cs = brief["cross_sell"]
    parts.append(f'Cross-sell (offer once, after reorder items): {cs["product"]}, suggest '
                 f'{cs["suggested_qty"]}, Rs {cs["unit_price_inr"]:g}; why: {cs["reason"]}.'
                 if cs else "Cross-sell: none, skip it.")
    parts.append("Quote last order only for the reorder items above. Use set_item for every quantity.")
    return " ".join(parts)


def compact_brief(brief: dict, complaints: list) -> dict:
    """What the voice model needs, and nothing else: fewer numbers to mix up."""
    def item(l):
        d = {"sku_id": l["sku_id"], "product": l["product"],
             "last_order": l["last_order_qty"], "suggest": l["suggested_qty"],
             "unit": l["unit"], "price_inr": l["unit_price_inr"]}
        if l["status"] == "lapsed":
            d["note"] = "not ordered for a long time; ask if they still stock it"
        if l["stock"] == "out_of_stock":
            alt = l.get("alternative")
            d["note"] = ("OUT OF STOCK, do not offer" +
                         (f"; offer {alt['product']} ({alt['sku_id']}) instead" if alt else ""))
        elif l.get("stock_note"):
            d["note"] = l["stock_note"]
        return d

    cs = brief["cross_sell"]
    return {
        "ok": True,
        "shop_name": brief["shop_name"],
        "language": brief["language"],
        "reorder_items": [item(l) for l in brief["focus_items"]],
        "other_products_they_buy": [l["product"] for l in brief["other_items"]],
        "cross_sell": cs and {"sku_id": cs["sku_id"], "product": cs["product"],
                              "suggest": cs["suggested_qty"], "price_inr": cs["unit_price_inr"],
                              "why": cs["reason"]},
        "open_complaints": [f'{c["Category"]}: {c["Description"]}' for c in complaints],
        "say": brief_sentence(brief, complaints),
        "message": (
            "First acknowledge any open complaint. Then go through reorder_items one by one, "
            "quoting last_order and asking how many this time. Offer cross_sell at most once, "
            "after the main items. Use set_item for every quantity the retailer gives."
        ),
    }


@app.post("/hooks/call_end", dependencies=[Depends(require_secret)])
async def call_end(request: Request):
    """Post-call hook. Payload shape is not confirmed yet: store it whole, and
    close the call row if we can identify it."""
    body = await read_body(request)
    call_id = _find(body, CALL_ID_KEYS)
    updated = 0
    if call_id:
        with tx() as cur:
            # Outcome stays whatever tools set it to; default to no_order / order_placed.
            updated = cur.execute(
                """UPDATE Calls SET Status='ended', Ended_At=%s, End_Payload=%s,
                       Outcome=COALESCE(Outcome, IF(EXISTS(SELECT 1 FROM Orders o
                           WHERE o.Call_ID=Calls.Call_ID), 'order_placed', 'no_order'))
                   WHERE Call_ID=%s""",
                (datetime.datetime.now(), json.dumps(body, default=str), call_id),
            )
    resp = {"ok": True, "call_id": call_id, "matched_call": bool(updated)}
    return reply("call_end", call_id, body, resp)


SARVAM_RUNTIME = "https://apps.sarvam.ai/api/app-runtime/"


@app.get("/api/sarvam/orgs/{org}/workspaces/{ws}/apps/{app_id}/url", dependencies=[Depends(local_only)])
async def sarvam_signed_url(org: str, ws: str, app_id: str, request: Request):
    """Proxy for the browser SDK (baseUrl="/api/sarvam/"). The SDK GETs this path
    for a one-time signed WebSocket URL; we add the voice-agent key server-side so
    it never reaches the browser. Audio then flows browser <-> Sarvam directly.
    Only the configured agent can be started through this proxy."""
    import httpx
    if (org, ws, app_id) != (config.SARVAM_ORG_ID, config.SARVAM_WORKSPACE_ID, config.SARVAM_APP_ID):
        raise HTTPException(status_code=403, detail="unknown agent")
    url = f"{SARVAM_RUNTIME}orgs/{org}/workspaces/{ws}/apps/{app_id}/url"
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(url, params=dict(request.query_params),
                             headers={"X-API-Key": config.SARVAM_VOICE_AGENT_API_KEY})
    return JSONResponse(status_code=r.status_code,
                        content=r.json() if r.headers.get("content-type", "").startswith("application/json")
                        else {"error": r.text})


@app.post("/hooks/call_start", dependencies=[Depends(require_secret)])
async def call_start(request: Request):
    """Post-start hook: just record the payload so we learn its shape."""
    body = await read_body(request)
    return reply("call_start", _find(body, CALL_ID_KEYS), body, {"ok": True})


# ---------------------------------------------------------------- order tools

from . import orders as O  # noqa: E402


async def gated(request: Request, endpoint: str, handler, need_verified: bool = True):
    """Shared plumbing for in-call tools: parse, pin call to retailer, enforce
    identity + do-not-call, run handler(cur, call, body) in one transaction, log."""
    body = await read_body(request)
    call_id, retailer_id, err = call_context(body)
    if err:
        return reply(endpoint, call_id, body, {"ok": False, "message": err})
    with tx() as cur:
        try:
            call = ensure_call(cur, call_id, retailer_id)
        except (LookupError, ValueError) as e:
            return reply(endpoint, call_id, body, {"ok": False, "message": str(e)})
        if need_verified and not call["Identity_Verified"]:
            resp = {"ok": False, "message": "Identity not verified. Call verify_identity first."}
        elif need_verified and call["Outcome"] in ("dnc", "wrong_person"):
            resp = {"ok": False, "message": "This call must not take orders. End politely."}
        else:
            resp = handler(cur, call, body)
    return reply(endpoint, call_id, body, json.loads(json.dumps(resp, default=str)))


def _products(cur) -> dict:
    cur.execute("SELECT * FROM Product_Master")
    return {p["SKU_ID"]: p for p in cur.fetchall()}


def _stock(cur, distributor_id: str, lock: bool = False) -> dict:
    cur.execute("SELECT SKU_ID, Available_Stock_Units FROM Distributor_Inventory "
                "WHERE Distributor_ID=%s" + (" FOR UPDATE" if lock else ""), (distributor_id,))
    return {r["SKU_ID"]: r["Available_Stock_Units"] for r in cur.fetchall()}


def _cart(cur, call_id: str, products: dict) -> tuple[list[dict], dict]:
    cur.execute("SELECT SKU_ID, Quantity_Units FROM Cart_Items WHERE Call_ID=%s ORDER BY SKU_ID",
                (call_id,))
    items = cur.fetchall()
    lines = []
    for i in items:
        p = products[i["SKU_ID"]]
        price = float(p["Distributor_Billing_Price_INR"])
        lines.append({"sku_id": i["SKU_ID"], "product": O.label(p), "qty": i["Quantity_Units"],
                      "unit": p["Selling_Unit"], "unit_price_inr": price,
                      "line_value_inr": round(price * i["Quantity_Units"], 2)})
    return items, {"items": lines, "total_inr": round(sum(l["line_value_inr"] for l in lines), 2)}


def _invalidate_readback(cur, call_id):
    cur.execute("UPDATE Calls SET Readback_Hash=NULL, Readback_At=NULL WHERE Call_ID=%s", (call_id,))


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@app.post("/tools/set_item", dependencies=[Depends(require_secret)])
async def set_item(request: Request):
    """Set (not add to) the quantity of one product in the cart. quantity 0 removes it.
    Setting rather than adding makes 'make it 15 instead of 10' (CS04) unambiguous."""
    def handler(cur, call, body):
        products = _products(cur)
        query = str(body.get("product") or "")
        cands = O.resolve_product(query, products)
        if not cands:
            return {"ok": False, "message": f"No product matches '{query}'. Ask which product they mean."}
        if len(cands) > 1:
            return {"ok": False, "needs_clarification": True,
                    "options": [{"sku_id": p["SKU_ID"], "product": O.label(p)} for p in cands],
                    "message": "Several products match. Ask which one (pack size) they mean."}
        p = cands[0]
        qty = _num(body.get("quantity"))
        if qty == 0:
            cur.execute("DELETE FROM Cart_Items WHERE Call_ID=%s AND SKU_ID=%s",
                        (call["Call_ID"], p["SKU_ID"]))
            _invalidate_readback(cur, call["Call_ID"])
            _, cart = _cart(cur, call["Call_ID"], products)
            return {"ok": True, "say": f"Removed {O.label(p)} from the order.",
                    "removed": O.label(p)}
        units, why = O.to_units(qty, str(body.get("unit") or ""), p)
        if why:
            return {"ok": False, "needs_clarification": True, "message": why}
        if units < int(p["MOQ_Units"]):
            return {"ok": False, "message": f"Minimum order is {p['MOQ_Units']} for {O.label(p)}."}
        avail = _stock(cur, call["Distributor_ID"]).get(p["SKU_ID"], 0)
        if avail <= 0:
            alt = None
            from .brief import find_alternative
            a = find_alternative(p, products, _stock(cur, call["Distributor_ID"]), set())
            if a:
                alt = {"sku_id": a["SKU_ID"], "product": O.label(a)}
            return {"ok": False, "out_of_stock": True, "alternative": alt,
                    "message": f"{O.label(p)} is out of stock and was NOT added. Tell them, and "
                               + (f"offer {alt['product']} once, without pressure." if alt
                                  else "don't push another product.")}
        if units > avail:
            return {"ok": False, "available": avail,
                    "say": f"NOT updated. The distributor has only {avail} of {O.label(p)}. "
                           f"Tell the retailer this and ask if they want {avail} instead. "
                           f"The order still has the previous quantity."}
        cur.execute("INSERT INTO Cart_Items (Call_ID, SKU_ID, Quantity_Units) VALUES (%s,%s,%s) "
                    "ON DUPLICATE KEY UPDATE Quantity_Units=VALUES(Quantity_Units)",
                    (call["Call_ID"], p["SKU_ID"], units))
        _invalidate_readback(cur, call["Call_ID"])
        _, cart = _cart(cur, call["Call_ID"], products)
        return {"ok": True,
                "say": f"Done: {units} {p['Selling_Unit']} of {O.label(p)} in the order "
                       f"(order total so far Rs {cart['total_inr']:g}).",
                "set": {"product": O.label(p), "qty": units}}
    return await gated(request, "set_item", handler)


@app.post("/tools/read_back", dependencies=[Depends(require_secret)])
async def read_back(request: Request):
    """Returns the exact order summary to read out, and records which cart was read.
    Must be called before asking for confirmation (CS17)."""
    def handler(cur, call, body):
        products = _products(cur)
        items, cart = _cart(cur, call["Call_ID"], products)
        if not items:
            return {"ok": False, "message": "The cart is empty. Nothing to confirm."}
        cur.execute("UPDATE Calls SET Readback_Hash=%s, Readback_At=NOW() WHERE Call_ID=%s",
                    (O.cart_hash(items), call["Call_ID"]))
        lines = "; ".join(f'{l["qty"]} {l["unit"]} {l["product"]}' for l in cart["items"])
        return {"ok": True,
                "say": f"Read this exactly: {lines}. Total Rs {cart['total_inr']:g}. "
                       "Then ask if you should place the order.",
                "total_inr": cart["total_inr"]}
    return await gated(request, "read_back", handler)


@app.post("/tools/confirm_order", dependencies=[Depends(require_secret)])
async def confirm_order(request: Request):
    """Places the order. Refuses unless the current cart is exactly the one last read
    back, re-checks stock under a row lock, decrements inventory, and writes the
    structured order for the distributor."""
    def handler(cur, call, body):
        products = _products(cur)
        cur.execute("SELECT Order_ID FROM Orders WHERE Call_ID=%s", (call["Call_ID"],))
        if (o := cur.fetchone()):
            return {"ok": True, "order_id": o["Order_ID"], "message": "Order was already placed."}
        items, cart = _cart(cur, call["Call_ID"], products)
        if not items:
            return {"ok": False, "message": "The cart is empty."}
        if call["Readback_Hash"] != O.cart_hash(items):
            return {"ok": False, "message": "The order changed since it was read back (or was "
                                           "never read back). Call read_back, read it out, and ask again."}
        stock = _stock(cur, call["Distributor_ID"], lock=True)
        short = [i for i in items if i["Quantity_Units"] > stock.get(i["SKU_ID"], 0)]
        if short:
            names = ", ".join(f'{O.label(products[i["SKU_ID"]])} (only {stock.get(i["SKU_ID"], 0)})'
                              for i in short)
            return {"ok": False, "message": f"Stock changed: {names}. Update with set_item and read back again."}

        cur.execute("SELECT Retailer_Name FROM Retailer_Master WHERE Retailer_ID=%s", (call["Retailer_ID"],))
        rname = cur.fetchone()["Retailer_Name"]
        cur.execute("SELECT COUNT(*) n FROM Orders WHERE DATE(Created_At)=CURDATE()")
        now = datetime.datetime.now()
        order_id = f"ORD-{now:%Y%m%d}-{cur.fetchone()['n'] + 1:04d}"
        record = {
            "order_id": order_id, "created_at": now.isoformat(timespec="seconds"),
            "retailer_id": call["Retailer_ID"], "retailer_name": rname,
            "distributor_id": call["Distributor_ID"], "call_id": call["Call_ID"],
            "channel": "ai_telecalling", "confirmation_status": "Confirmed",
            "lines": cart["items"], "order_value_inr": cart["total_inr"],
            "currency": "INR", "price_basis": "Distributor_Billing_Price_INR",
        }
        cur.execute("INSERT INTO Orders (Order_ID, Call_ID, Retailer_ID, Distributor_ID, "
                    "Order_Value_INR, Order_JSON) VALUES (%s,%s,%s,%s,%s,%s)",
                    (order_id, call["Call_ID"], call["Retailer_ID"], call["Distributor_ID"],
                     cart["total_inr"], json.dumps(record)))
        for l in cart["items"]:
            cur.execute("INSERT INTO Order_Lines VALUES (%s,%s,%s,%s,%s)",
                        (order_id, l["sku_id"], l["qty"], l["unit_price_inr"], l["line_value_inr"]))
            left = stock[l["sku_id"]] - l["qty"]
            cur.execute("UPDATE Distributor_Inventory SET Available_Stock_Units=%s, Stock_Status=%s, "
                        "Last_Updated=CURDATE() WHERE Distributor_ID=%s AND SKU_ID=%s",
                        (left, O.stock_status(left, config.LOW_STOCK_MAX), call["Distributor_ID"], l["sku_id"]))
        cur.execute("DELETE FROM Cart_Items WHERE Call_ID=%s", (call["Call_ID"],))
        cur.execute("UPDATE Calls SET Outcome='order_placed' WHERE Call_ID=%s", (call["Call_ID"],))
        ref = order_id[-4:]
        return {"ok": True,
                "say": f"Order placed. Order number {' '.join(ref)}, total Rs {cart['total_inr']:g}. "
                       "Thank them and close the call.",
                "order_id": order_id, "order_value_inr": cart["total_inr"]}
    return await gated(request, "confirm_order", handler)


def _set_outcome(cur, call_id, outcome, only_if_empty=True):
    cur.execute("UPDATE Calls SET Outcome=%s WHERE Call_ID=%s"
                + (" AND (Outcome IS NULL OR Outcome='no_order')" if only_if_empty else ""),
                (outcome, call_id))


@app.post("/tools/log_callback", dependencies=[Depends(require_secret)])
async def log_callback(request: Request):
    """Retailer is busy / wants a call later (CS02, CS10 with a time)."""
    def handler(cur, call, body):
        when_text = str(body.get("when") or "")[:200]
        when_at = None
        if body.get("callback_time"):
            try:
                when_at = datetime.datetime.fromisoformat(str(body["callback_time"]))
            except ValueError:
                pass
        cur.execute("INSERT INTO Callbacks (Retailer_ID, Call_ID, Requested_At, Requested_Text, Reason) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    (call["Retailer_ID"], call["Call_ID"], when_at, when_text,
                     str(body.get("reason") or "")[:200]))
        _set_outcome(cur, call["Call_ID"], "callback")
        return {"ok": True, "message": f"Callback noted ({when_text or 'time not given'}). "
                                       "Confirm the time back to them and end politely."}
    # A busy shopkeeper may ask for a callback before identity is fully confirmed.
    return await gated(request, "log_callback", handler, need_verified=False)


COMPLAINT_CATEGORIES = {"wrong_quantity", "wrong_item", "damaged", "late_delivery", "pricing", "other"}


@app.post("/tools/log_complaint", dependencies=[Depends(require_secret)])
async def log_complaint(request: Request):
    def handler(cur, call, body):
        cat = str(body.get("category") or "other").lower()
        cat = cat if cat in COMPLAINT_CATEGORIES else "other"
        desc = str(body.get("description") or "").strip()[:2000]
        if not desc:
            return {"ok": False, "message": "Ask what went wrong, then log it with a description."}
        cur.execute("INSERT INTO Complaints (Retailer_ID, Call_ID, Category, Description) "
                    "VALUES (%s,%s,%s,%s)", (call["Retailer_ID"], call["Call_ID"], cat, desc))
        cid = cur.lastrowid
        # Complaints about a previous order always get a human follow-up.
        cur.execute("INSERT INTO Escalations (Retailer_ID, Call_ID, Reason) VALUES (%s,%s,%s)",
                    (call["Retailer_ID"], call["Call_ID"], f"Complaint #{cid} ({cat}): {desc[:200]}"))
        return {"ok": True, "complaint_id": cid,
                "message": "Complaint recorded and a sales rep will follow up. Apologise, tell them "
                           "the reference number, and only then ask if they still want to order."}
    return await gated(request, "log_complaint", handler)


@app.post("/tools/request_human", dependencies=[Depends(require_secret)])
async def request_human(request: Request):
    """Retailer asks for a person, or the agent can't handle the query (CS10)."""
    def handler(cur, call, body):
        reason = str(body.get("reason") or "Retailer asked for a sales representative")[:300]
        cur.execute("INSERT INTO Escalations (Retailer_ID, Call_ID, Reason) VALUES (%s,%s,%s)",
                    (call["Retailer_ID"], call["Call_ID"], reason))
        cur.execute("INSERT INTO Callbacks (Retailer_ID, Call_ID, Requested_Text, Reason) "
                    "VALUES (%s,%s,%s,%s)", (call["Retailer_ID"], call["Call_ID"],
                                              str(body.get("when") or "")[:200], "Human escalation"))
        _set_outcome(cur, call["Call_ID"], "escalated")
        return {"ok": True, "message": "Escalated. Tell them a sales representative will call them "
                                       "back, and end politely. Don't argue or delay."}
    return await gated(request, "request_human", handler, need_verified=False)


@app.post("/tools/mark_dnc", dependencies=[Depends(require_secret)])
async def mark_dnc(request: Request):
    """Retailer says don't call again (CS16)."""
    def handler(cur, call, body):
        cur.execute("UPDATE Retailer_Preferences SET Do_Not_Call_Flag='Yes' WHERE Retailer_ID=%s",
                    (call["Retailer_ID"],))
        cur.execute("INSERT INTO DNC_Requests (Retailer_ID, Call_ID, Note) VALUES (%s,%s,%s)",
                    (call["Retailer_ID"], call["Call_ID"], str(body.get("note") or "")[:300]))
        _set_outcome(cur, call["Call_ID"], "dnc", only_if_empty=False)
        return {"ok": True, "message": "Do-not-call recorded. Apologise for the disturbance and end."}
    return await gated(request, "mark_dnc", handler, need_verified=False)


INSIGHT_TYPES = {"competitor_promotion", "competitor_pricing", "demand_signal", "product_feedback", "other"}


@app.post("/tools/log_insight", dependencies=[Depends(require_secret)])
async def log_insight(request: Request):
    """Market intelligence the retailer volunteers (CS19)."""
    def handler(cur, call, body):
        t = str(body.get("insight_type") or "other").lower()
        cur.execute("INSERT INTO Market_Insights (Retailer_ID, Call_ID, Insight_Type, Brand, Details) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    (call["Retailer_ID"], call["Call_ID"], t if t in INSIGHT_TYPES else "other",
                     str(body.get("brand") or "")[:50] or None, str(body.get("details") or "")[:2000]))
        return {"ok": True, "message": "Noted. Thank them for the information; don't push an order."}
    return await gated(request, "log_insight", handler)


@app.post("/tools/end_without_order", dependencies=[Depends(require_secret)])
async def end_without_order(request: Request):
    """Retailer declines or is fully stocked (CS09). Records the outcome; no order."""
    def handler(cur, call, body):
        # declined = retailer doesn't want to order at all; stocked = has enough for now.
        kind = str(body.get("reason") or "").lower()
        _set_outcome(cur, call["Call_ID"], "not_interested" if "declin" in kind else "no_order")
        return {"ok": True, "message": "Noted. Thank them politely and end the call."}
    return await gated(request, "end_without_order", handler, need_verified=False)


# ---------------------------------------------------------------- distributor side

@app.get("/distributor/{distributor_id}/orders")
def distributor_orders(distributor_id: str, status: str = "Pending",
                       _=Depends(require_secret)):
    """What a distributor's order system would pull: confirmed orders as JSON."""
    with tx() as cur:
        cur.execute("SELECT Order_JSON, Distributor_Status FROM Orders WHERE Distributor_ID=%s "
                    "AND Distributor_Status=%s ORDER BY Created_At", (distributor_id, status))
        rows = cur.fetchall()
    return {"distributor_id": distributor_id,
            "orders": [{**json.loads(r["Order_JSON"]), "distributor_status": r["Distributor_Status"]}
                       for r in rows]}


app.include_router(console_router)


@app.post("/tools/product_info", dependencies=[Depends(require_secret)])
async def product_info(request: Request):
    """Catalogue lookup for retailer questions: pack sizes, prices, stock.
    Price quoted is the distributor billing price (what the retailer pays); MRP is
    reference. Stock is the distributor's live available quantity."""
    def handler(cur, call, body):
        products = _products(cur)
        query = str(body.get("query") or "")
        cands = O.resolve_product(query, products)
        if not cands:
            brands = sorted({p["Brand"] for p in products.values()})
            return {"ok": False, "say": f"No Marico product matches '{query}'. We sell: "
                                        f"{', '.join(brands)}. Ask which product they mean."}
        stock = _stock(cur, call["Distributor_ID"])
        def status(sku):
            n = stock.get(sku, 0)
            return "out of stock" if n <= 0 else f"{n} available with the distributor"
        rows = [f'{O.label(p)}: Rs {float(p["Distributor_Billing_Price_INR"]):g} per {p["Selling_Unit"]} '
                f'(MRP Rs {float(p["MRP_INR"]):g}), {status(p["SKU_ID"])}' for p in cands[:6]]
        return {"ok": True, "say": "; ".join(rows) + ". The first price is what the retailer pays.",
                "matches": [{"sku_id": p["SKU_ID"], "product": O.label(p)} for p in cands[:6]]}
    return await gated(request, "product_info", handler)
