"""Order-taking rules: product matching, unit handling, cart validation.

Pure functions over plain dicts, so every rule the agent depends on is unit
tested without a database or a voice call.
"""
import hashlib
import json
import re

BRAND_ALIASES = {
    "parachute": "Parachute", "parashoot": "Parachute", "parashute": "Parachute",
    "saffola": "Saffola", "safola": "Saffola",
    "livon": "Livon", "lavon": "Livon",
    "setwet": "Set Wet", "set wet": "Set Wet",
    "nihar": "Nihar",
}
# Words that point to a product line within a brand.
KEYWORDS = {
    "gold": "Gold", "active": "Active", "masala": "Masala", "oats": "Oats",
    "honey": "Honey", "peanut": "Peanut", "butter": "Butter", "serum": "Serum",
    "gel": "Gel", "deo": "Deodorant", "deodorant": "Deodorant", "cream": "Cream",
    "jasmine": "Jasmine", "aloe": "Aloe", "naturals": "Naturals",
}

SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|l|ltr|litre|liter|litres|liters|g|gm|gram|grams|kg|kilo)\b")


def _norm_size(num: str, unit: str) -> tuple[float, str]:
    """Normalise a size to (amount, 'ml'|'g')."""
    v = float(num)
    if unit in ("l", "ltr", "litre", "liter", "litres", "liters"):
        return v * 1000, "ml"
    if unit in ("kg", "kilo"):
        return v * 1000, "g"
    if unit in ("g", "gm", "gram", "grams"):
        return v, "g"
    return v, "ml"


def pack_size(p: dict) -> tuple[float, str]:
    m = SIZE_RE.search(p["Pack_Size"].lower())
    return _norm_size(m.group(1), m.group(2))


def label(p: dict) -> str:
    return f'{p["Product_Name"]} {p["Pack_Size"]}'


def resolve_product(query: str, products: dict) -> list[dict]:
    """Return candidate SKUs for what the retailer said, best first.

    Exact SKU ids win. Otherwise brand, product-line keywords and pack size all
    narrow the list; anything not mentioned stays open, so 'Parachute small
    bottle' returns every Parachute SKU and the agent must ask (CS12)."""
    q = query.strip().lower()
    if q.upper() in products:
        return [products[q.upper()]]
    q = q.replace("-", " ")
    q = re.sub(r"(\d)\s*(?=[a-z])", r"\1 ", q)  # '500ml' -> '500 ml'
    q = q.replace("set wet", "setwet")

    cands = list(products.values())
    brands = {b for alias, b in BRAND_ALIASES.items() if re.search(rf"\b{alias.replace(' ', '')}\b", q)}
    if brands:
        cands = [p for p in cands if p["Brand"] in brands]
    words = {kw for w, kw in KEYWORDS.items() if re.search(rf"\b{w}\b", q)}
    if words:
        narrowed = [p for p in cands if all(w.lower() in p["Product_Name"].lower() for w in words)]
        cands = narrowed or cands
    # "coconut oil" with Parachute: exclude Advansed variants / hair cream unless named
    if "oil" in q and not words:
        cands = [p for p in cands if "Oil" in p["Product_Name"] and "Advansed" not in p["Product_Name"]] or cands
    m = SIZE_RE.search(q)
    if m:
        size = _norm_size(m.group(1), m.group(2))
        sized = [p for p in cands if pack_size(p) == size]
        cands = sized  # a size that doesn't exist must not silently match another
    if not brands and not words and not m:
        return []
    return cands


# Units we can convert without guessing. "box", "case", "carton", "peti" are
# deliberately absent: the dataset gives no pack-per-box conversion (CS07).
PIECE_UNITS = {"piece", "pieces", "pcs", "pc", "unit", "units", "packet", "packets",
               "pack", "packs", "bottle", "bottles", "sachet", "sachets", "jar", "jars",
               "tube", "tubes", "can", "cans", "nos", "number", ""}
DOZEN_UNITS = {"dozen", "dozens", "darjan", "darzan"}
VOLUME_UNITS = {"litre", "litres", "liter", "liters", "ltr", "l"}
BOX_UNITS = {"box", "boxes", "case", "cases", "carton", "cartons", "peti", "crate",
             "crates", "bundle", "bundles"}


def to_units(qty: float, unit: str, product: dict) -> tuple[int | None, str | None]:
    """Convert what the retailer said into selling units.
    Returns (units, None) or (None, reason the agent must clarify)."""
    unit = (unit or "").strip().lower()
    if qty is None or qty <= 0:
        return None, "Quantity must be a positive number. Ask how many they want."
    if unit in BOX_UNITS:
        return None, (f"We don't have a box/case conversion for {label(product)}. Ask how many "
                      f"pieces ({product['Selling_Unit']}) they want instead of guessing.")
    if unit in DOZEN_UNITS:
        qty = qty * 12
    elif unit in VOLUME_UNITS:
        size, kind = pack_size(product)
        if kind != "ml":
            return None, f"{label(product)} is sold by weight, not litres. Ask how many packs."
        packs = qty * 1000 / size
        if abs(packs - round(packs)) > 1e-9:
            return None, (f"{qty:g} litres doesn't divide into {product['Pack_Size']} packs. "
                          "Ask how many packs they want.")
        qty = packs
    elif unit not in PIECE_UNITS:
        return None, f"Unit '{unit}' isn't clear. Ask how many {product['Selling_Unit']}s they want."
    if abs(qty - round(qty)) > 1e-9:
        return None, "Quantity must be a whole number of packs. Ask them to confirm."
    return int(round(qty)), None


def cart_hash(items: list[dict]) -> str:
    """Fingerprint of the cart (SKU + quantity). confirm_order compares this to
    the hash stored at read-back, so any change after read-back blocks confirmation."""
    key = sorted((i["SKU_ID"], int(i["Quantity_Units"])) for i in items)
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def stock_status(units: int, low_max: int) -> str:
    if units <= 0:
        return "Out of stock"
    return "Low stock" if units <= low_max else "Available"
