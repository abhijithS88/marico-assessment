from backend.brief import build_brief, find_alternative, usual_order_qty

P = lambda sku, brand, name, size, cat, price, unit="piece": dict(
    SKU_ID=sku, Brand=brand, Product_Name=name, Pack_Size=size, Category=cat,
    Distributor_Billing_Price_INR=price, Selling_Unit=unit, MOQ_Units=1)

PRODUCTS = {p["SKU_ID"]: p for p in [
    P("P001", "Parachute", "Parachute Coconut Oil", "500 ml", "Coconut oil", 176),
    P("P002", "Parachute", "Parachute Coconut Oil", "200 ml", "Coconut oil", 84),
    P("P006", "Saffola", "Saffola Gold", "1 litre", "Edible oil", 168, "1-litre pack"),
    P("P007", "Saffola", "Saffola Gold", "5 litre", "Edible oil", 820, "5-litre pack"),
    P("P012", "Livon", "Livon Serum", "100 ml", "Personal care", 144),
    P("P013", "Livon", "Livon Serum", "50 ml", "Personal care", 84),
    P("P009", "Saffola", "Saffola Oats", "500 g", "Foods", 152),
    P("P010", "Saffola", "Saffola Oats", "1 kg", "Foods", 280),
    P("P020", "Saffola", "Saffola Peanut Butter", "340 g", "Foods", 200),
    P("P017", "Nihar", "Nihar Naturals Coconut Oil", "200 ml", "Coconut oil", 76),
]}
RETAILER = dict(Retailer_ID="R999", Retailer_Name="Test Store", City="Pune")


def prefs(opp="No clear opportunity", freq=30, brands="Parachute"):
    return dict(Purchase_Frequency_Days=freq, Typical_Order_Value_INR=5000,
                Cross_Sell_Opportunity=opp, Preferred_Brands=brands,
                Preferred_Language="Hindi")


def hist(sku, days, avg=10, last=8):
    return dict(SKU_ID=sku, Days_Since_Last_Order=days, Average_Monthly_Quantity_Units=avg,
                Last_Order_Quantity_Units=last, Previous_Order_Quantity_Units=last)


def test_usual_order_qty_is_median_of_history():
    assert usual_order_qty(18, 12, 16) == 16
    assert usual_order_qty(6, 3, 6) == 6
    assert usual_order_qty(0, 0, 0) == 1


def test_due_items_lead_and_not_due_are_left_out_of_focus():
    b = build_brief(RETAILER, prefs(freq=30),
                    [hist("P001", 28), hist("P002", 5)], PRODUCTS,
                    {"P001": 100, "P002": 100}, 15)
    assert [l["sku_id"] for l in b["focus_items"]] == ["P001"]
    assert b["other_items"][0]["sku_id"] == "P002"


def test_suggestion_capped_to_stock_with_note():
    b = build_brief(RETAILER, prefs(), [hist("P001", 30, avg=20)], PRODUCTS, {"P001": 7}, 15)
    item = b["focus_items"][0]
    assert item["suggested_qty"] == 7 and item["stock"] == "low"
    assert "only 7" in item["stock_note"]


def test_out_of_stock_offers_same_category_alternative_same_brand_first():
    b = build_brief(RETAILER, prefs(), [hist("P012", 30)], PRODUCTS,
                    {"P012": 0, "P013": 20}, 15)
    item = b["focus_items"][0]
    assert item["stock"] == "out_of_stock" and item["suggested_qty"] == 0
    assert item["alternative"]["sku_id"] == "P013"


def test_alternative_none_when_category_all_out_of_stock():
    assert find_alternative(PRODUCTS["P006"], PRODUCTS, {"P006": 0, "P007": 0}, set()) is None


def test_lapsed_status():
    b = build_brief(RETAILER, prefs(freq=10), [hist("P001", 30)], PRODUCTS, {"P001": 50}, 15)
    assert b["focus_items"][0]["status"] == "lapsed"


def test_cross_sell_new_to_store_skips_owned_and_out_of_stock():
    b = build_brief(RETAILER, prefs("Livon / Set Wet personal care cross-sell"),
                    [hist("P001", 30)], PRODUCTS, {"P001": 50, "P012": 0, "P013": 40}, 15)
    assert b["cross_sell"]["sku_id"] == "P013"
    assert b["cross_sell"]["type"] == "new_to_store"
    assert 2 <= b["cross_sell"]["suggested_qty"] <= 6


def test_trade_up_ignored_when_retailer_never_bought_200ml():
    b = build_brief(RETAILER, prefs("Parachute 200 ml to 500 ml trade-up"),
                    [hist("P006", 30)], PRODUCTS, {"P001": 50, "P006": 50}, 15)
    assert b["cross_sell"] is None


def test_trade_up_offered_when_200ml_buyer():
    b = build_brief(RETAILER, prefs("Parachute 200 ml to 500 ml trade-up"),
                    [hist("P002", 30, avg=30)], PRODUCTS, {"P001": 50, "P002": 50}, 15)
    assert b["cross_sell"]["sku_id"] == "P001" and b["cross_sell"]["type"] == "trade_up"


def test_cross_sell_never_duplicates_a_focus_item():
    b = build_brief(RETAILER, prefs("Saffola Gold replenishment"),
                    [hist("P006", 30)], PRODUCTS, {"P006": 50, "P007": 50}, 15)
    focus = {l["sku_id"] for l in b["focus_items"]}
    assert b["cross_sell"] is None or b["cross_sell"]["sku_id"] not in focus


def test_alternative_prefers_same_product_other_size():
    alt = find_alternative(PRODUCTS["P010"], PRODUCTS, {"P010": 0, "P009": 20, "P020": 20}, set())
    assert alt["SKU_ID"] == "P009"   # Oats 500 g, not Peanut Butter
