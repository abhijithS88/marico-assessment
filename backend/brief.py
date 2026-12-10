"""Pre-call brief: what to replenish, how much, and one cross-sell.

Pure functions over plain dicts (DB rows), so the business rules are testable
without a database. All quantities are in selling units (Product_Master).
"""
import math

# How far into the retailer's buying cycle a SKU must be before we push it.
DUE_RATIO = 0.75
# A SKU this far past its cycle is probably being bought elsewhere: win-back pitch.
LAPSED_RATIO = 2.5
# How many replenishment items the agent leads with; the rest are mentioned only if asked.
FOCUS_ITEMS = 4
# Trial quantity for a product the retailer has never bought: ~8% of their
# typical order value, clamped to a small range so it never feels pushy.
TRIAL_SHARE = 0.08
TRIAL_MIN, TRIAL_MAX = 2, 6


def usual_order_qty(last: int, previous: int, avg_monthly: int) -> int:
    """What this retailer normally orders of this SKU: the median of their last two
    orders and their monthly average. In the dataset, order sizes track monthly
    volume even for retailers whose Purchase_Frequency_Days is ~2 weeks, so scaling
    by frequency would undersell; we anchor on what they actually order instead
    and use frequency only to decide what is due."""
    return max(1, sorted([last, previous, avg_monthly])[1])


def stock_label(units: int, low_max: int) -> str:
    if units <= 0:
        return "out_of_stock"
    return "low" if units <= low_max else "ok"


def find_alternative(sku: dict, products: dict, stock: dict, exclude: set) -> dict | None:
    """In-stock substitute for an unavailable SKU, within the same category: same
    product in another size first, then same brand, then closest price. Returns None rather than offering something irrelevant."""
    cands = [
        p for p in products.values()
        if p["SKU_ID"] != sku["SKU_ID"] and p["SKU_ID"] not in exclude
        and p["Category"] == sku["Category"] and stock.get(p["SKU_ID"], 0) > 0
    ]
    if not cands:
        return None
    price = float(sku["Distributor_Billing_Price_INR"])
    # Same product in another pack size first, then same brand, then closest price.
    cands.sort(key=lambda p: (p["Product_Name"] != sku["Product_Name"],
                              p["Brand"] != sku["Brand"],
                              abs(float(p["Distributor_Billing_Price_INR"]) - price)))
    return cands[0]


def product_label(p: dict) -> str:
    return f'{p["Product_Name"]} {p["Pack_Size"]}'


def build_brief(retailer: dict, prefs: dict, history: list[dict], products: dict,
                stock: dict, low_max: int) -> dict:
    """
    retailer: Retailer_Master row; prefs: Retailer_Preferences row
    history:  Purchase_History rows for this retailer
    products: SKU_ID -> Product_Master row
    stock:    SKU_ID -> Available_Stock_Units at the retailer's distributor
    """
    freq = int(prefs["Purchase_Frequency_Days"])
    bought = {h["SKU_ID"] for h in history}

    lines = []
    for h in history:
        p = products[h["SKU_ID"]]
        avail = stock.get(h["SKU_ID"], 0)
        ratio = h["Days_Since_Last_Order"] / freq
        want = max(usual_order_qty(h["Last_Order_Quantity_Units"],
                                   h["Previous_Order_Quantity_Units"],
                                   h["Average_Monthly_Quantity_Units"]),
                   int(p["MOQ_Units"]))
        line = {
            "sku_id": p["SKU_ID"],
            "product": product_label(p),
            "brand": p["Brand"],
            "last_order_qty": h["Last_Order_Quantity_Units"],
            "previous_order_qty": h["Previous_Order_Quantity_Units"],
            "avg_monthly_qty": h["Average_Monthly_Quantity_Units"],
            "days_since_last_order": h["Days_Since_Last_Order"],
            "status": "lapsed" if ratio >= LAPSED_RATIO else "due" if ratio >= DUE_RATIO else "not_due",
            "suggested_qty": min(want, avail),
            "unit": p["Selling_Unit"],
            "unit_price_inr": float(p["Distributor_Billing_Price_INR"]),
            "stock": stock_label(avail, low_max),
        }
        if avail <= 0:
            alt = find_alternative(p, products, stock, exclude=set())
            line["alternative"] = alt and {
                "sku_id": alt["SKU_ID"], "product": product_label(alt),
                "in_stock_units": stock[alt["SKU_ID"]],
            }
        elif avail < want:
            line["stock_note"] = f"only {avail} available, wanted {want}"
        lines.append(line)

    # Lead with what's due and worth the most; lapsed SKUs after; not-due last.
    rank = {"due": 0, "lapsed": 1, "not_due": 2}
    lines.sort(key=lambda l: (rank[l["status"]], l["stock"] == "out_of_stock",
                              -l["suggested_qty"] * l["unit_price_inr"]))
    focus = [l for l in lines if l["status"] != "not_due"][:FOCUS_ITEMS]
    others = [l for l in lines if l not in focus]

    cross = pick_cross_sell(prefs, bought, {l["sku_id"] for l in focus}, lines,
                            products, stock)

    est = sum(l["suggested_qty"] * l["unit_price_inr"] for l in focus)
    if cross:
        est += cross["suggested_qty"] * cross["unit_price_inr"]

    return {
        "retailer_id": retailer["Retailer_ID"],
        "shop_name": retailer["Retailer_Name"],
        "city": retailer["City"],
        "language": prefs["Preferred_Language"],
        "preferred_brands": prefs["Preferred_Brands"],
        "purchase_frequency_days": freq,
        "typical_order_value_inr": prefs["Typical_Order_Value_INR"],
        "focus_items": focus,
        "other_items": [
            {k: l[k] for k in ("sku_id", "product", "last_order_qty", "status", "stock")}
            for l in others
        ],
        "cross_sell": cross,
        "suggested_order_value_inr": round(est, 2),
    }


# Cross_Sell_Opportunity label -> candidate SKUs, in order of preference.
CROSS_SELL_CANDIDATES = {
    "Saffola Gold replenishment": ["P006", "P007"],
    "Parachute 200 ml to 500 ml trade-up": ["P001"],
    "Livon / Set Wet personal care cross-sell": ["P012", "P014", "P013", "P015"],
    "Saffola Oats cross-sell": ["P009", "P011", "P010"],
}


def pick_cross_sell(prefs, bought, focus_skus, lines, products, stock) -> dict | None:
    """At most one recommendation, chosen from the retailer's labelled opportunity.

    The labels in the data don't always match purchase history (e.g. a 'trade-up'
    retailer who never bought the 200 ml pack), so each label is checked against
    what the retailer actually buys before it is used.
    """
    label = prefs["Cross_Sell_Opportunity"]
    cands = CROSS_SELL_CANDIDATES.get(label)
    if not cands:
        return None
    by_sku = {l["sku_id"]: l for l in lines}
    typical = float(prefs["Typical_Order_Value_INR"])

    def trial_qty(p):
        q = round(TRIAL_SHARE * typical / float(p["Distributor_Billing_Price_INR"]))
        return max(TRIAL_MIN, min(TRIAL_MAX, q), int(p["MOQ_Units"]))

    if label == "Saffola Gold replenishment":
        # Retailer already buys Saffola Gold: nudge the reorder if it isn't already
        # in the focus list. Otherwise introduce it at a trial quantity.
        for sku in cands:
            if sku in bought and sku not in focus_skus and stock.get(sku, 0) > 0:
                l = by_sku[sku]
                return _cross(products[sku], "replenishment",
                              min(max(l["suggested_qty"], 1), stock[sku]), stock,
                              f'usually orders about {l["avg_monthly_qty"]}/month')
        if any(s in bought for s in cands):
            return None  # already covered by the focus list
    elif label == "Parachute 200 ml to 500 ml trade-up":
        if "P002" in bought and "P001" not in focus_skus and stock.get("P001", 0) > 0:
            base = by_sku["P002"]["suggested_qty"]
            # Shift about a third of their 200 ml volume (in ml) into 500 ml packs.
            q = max(TRIAL_MIN, math.ceil(base / 3 * 200 / 500))
            return _cross(products["P001"], "trade_up", min(q, stock["P001"]), stock,
                          "buys Parachute 200 ml; 500 ml gives better value per ml")
        if "P002" not in bought:
            return None  # label doesn't fit this retailer's history

    # New-to-store cross-sell: first in-stock candidate the retailer has never bought,
    # preferring brands they already like.
    liked = [b.strip() for b in prefs["Preferred_Brands"].split(",")]
    fresh = [s for s in cands if s not in bought and stock.get(s, 0) > 0]
    fresh.sort(key=lambda s: products[s]["Brand"] not in liked)
    if not fresh:
        return None
    p = products[fresh[0]]
    return _cross(p, "new_to_store", min(trial_qty(p), stock[p["SKU_ID"]]), stock,
                  f'not bought before; fits "{label}"')


def _cross(p, kind, qty, stock, reason):
    return {
        "sku_id": p["SKU_ID"],
        "product": product_label(p),
        "type": kind,
        "suggested_qty": qty,
        "unit": p["Selling_Unit"],
        "unit_price_inr": float(p["Distributor_Billing_Price_INR"]),
        "reason": reason,
        "in_stock_units": stock[p["SKU_ID"]],
    }
