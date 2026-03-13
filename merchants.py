"""Merchant → budget category mapping for 돈 지킴이.

Keywords are matched longest-first against lowercased transaction descriptions
so that specific patterns (e.g. "google *lucky defense") take priority over
shorter ones (e.g. "google"). Entries containing ".*" are treated as regex.
"""

import json
import os
import re

# Path to custom merchants file
_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
_CUSTOM_MERCHANTS_PATH = os.path.join(_DATA_DIR, "custom_merchants.json")

# ── Default merchant mappings (code-level, not editable via UI) ──
# Sorted logically by category; actual matching order is longest-first at runtime.
MERCHANT_CATEGORIES = {
    # ── 고정비: 모기지/대출 (mortgage_loans) ──
    "mortgage payment": "mortgage_loans",
    "auto loan": "mortgage_loans",
    "dept education": "mortgage_loans",
    "student ln": "mortgage_loans",
    "personal loan a": "mortgage_loans",
    "personal loan b": "mortgage_loans",

    # ── 고정비: 카드 결제 (card_payments) ──
    "credit crd autopay": "card_payments",
    "payment to card": "card_payments",
    "payment thank you": "card_payments",
    "card autopay": "card_payments",
    "cc payment": "card_payments",

    # ── 고정비: 공과금 (utilities) ──
    "power company": "utilities",
    "water company": "utilities",
    "gas company": "utilities",
    "spectrum": "utilities",

    # ── 고정비: 보험 (insurance) ──
    "adt security": "insurance",
    "allstate": "insurance",

    # ── 고정비: 육아 (childcare) ──
    "hot lunch online": "childcare",
    "hot lunch": "childcare",
    "brightwheel": "childcare",
    "brghtwhl": "childcare",
    "montessori": "childcare",
    "mgmlearn": "childcare",
    "jungle jim": "childcare",
    "junglejim": "childcare",
    "twinkl": "childcare",

    # ── 고정비: 구독 서비스 (subscriptions) ──
    "google *webull": "subscriptions",
    "joinfightcamp": "subscriptions",
    "youtubepremi": "subscriptions",
    "notion labs": "subscriptions",
    "fight camp": "subscriptions",
    "google one": "subscriptions",
    "claude.ai": "subscriptions",
    "anthropic": "subscriptions",
    "metricool": "subscriptions",
    "experian": "subscriptions",
    "audible": "subscriptions",
    "netflix": "subscriptions",
    "spotify": "subscriptions",
    "youtube": "subscriptions",
    "chatgpt": "subscriptions",
    "openai": "subscriptions",
    "norton": "subscriptions",
    "adobe": "subscriptions",
    "endel": "subscriptions",
    "hulu": "subscriptions",

    # ── 고정비: 홈서비스 (home_services) ──
    "wayne's pest": "home_services",
    "insight pest": "home_services",
    "pest control": "home_services",
    "tidal wave": "home_services",
    "lawn love": "home_services",
    "trugreen": "home_services",

    # ── 변동비: 식료품 (groceries) ──
    "costco whse": "groceries",
    "wm supercenter": "groceries",
    "korean grocery": "groceries",
    "instacart": "groceries",
    "wal-mart": "groceries",
    "walmart": "groceries",
    "kimcook": "groceries",
    "k market": "groceries",
    "costco": "groceries",
    "publix": "groceries",
    "h mart": "groceries",
    "hmart": "groceries",

    # ── 변동비: 직장 점심 (work_meals) ──
    "company cafe": "work_meals",
    "work cafeteria": "work_meals",
    "canteen": "work_meals",

    # ── 변동비: 외식/배달 (dining_out) ──
    "dd *doordash": "dining_out",
    "volcano hot pot": "dining_out",
    "good mong kok": "dining_out",
    "st bernardos": "dining_out",
    "nana's thai": "dining_out",
    "burger king": "dining_out",
    "fh pokemen": "dining_out",
    "lee gimbap": "dining_out",
    "whataburger": "dining_out",
    "el presidio": "dining_out",
    "five guys": "dining_out",
    "papa john": "dining_out",
    "uber eats": "dining_out",
    "krispy kre": "dining_out",
    "doordash": "dining_out",
    "ubereats": "dining_out",
    "khoodles": "dining_out",
    "dominos": "dining_out",
    "ravello": "dining_out",
    "pokemen": "dining_out",
    "panera": "dining_out",
    "wendys": "dining_out",
    "popeyes": "dining_out",
    "kyoto": "dining_out",
    "k-wok": "dining_out",

    # ── 변동비: Amazon (shopping_amazon) ──
    "amzn.com": "shopping_amazon",
    "amazon": "shopping_amazon",
    "amzn": "shopping_amazon",

    # ── 변동비: 주유 (gas) ──
    # Regex patterns — ".*" triggers re.search() instead of plain "in"
    "wal-mart.*gas": "gas",
    "walmart.*gas": "gas",
    "racetrac": "gas",
    "mapco": "gas",
    "shell": "gas",

    # ── 변동비: 개인 지출 (personal) ──
    "starbucks": "personal",

    # ── 변동비: 기타 (misc) ──
    "car service": "misc",
    "hims and hers": "misc",
    "massage envy": "misc",
    "uber *trip": "misc",
    "uber*trip": "misc",
    "orthonow": "misc",
    "michaels": "misc",
    "inmotion": "misc",
    "dental": "misc",
    "target": "misc",
    "temu": "misc",
    "kohl": "misc",
    "h&m": "misc",
    "cvs": "misc",
}


# ---------------------------------------------------------------------------
# Custom merchants (user-editable via UI, persisted to JSON)
# ---------------------------------------------------------------------------

def _load_custom_merchants() -> dict:
    """Load custom merchants from JSON file."""
    if os.path.exists(_CUSTOM_MERCHANTS_PATH):
        try:
            with open(_CUSTOM_MERCHANTS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return {}
    return {}


def _save_custom_merchants(customs: dict):
    """Save custom merchants to JSON file."""
    os.makedirs(_DATA_DIR, exist_ok=True)
    with open(_CUSTOM_MERCHANTS_PATH, "w", encoding="utf-8") as f:
        json.dump(customs, f, indent=2, ensure_ascii=False)


def get_all_merchants() -> dict:
    """Get merged dict of default + custom merchants. Custom overrides default."""
    merged = dict(MERCHANT_CATEGORIES)
    customs = _load_custom_merchants()
    merged.update(customs)
    return merged


def save_custom_merchant(keyword: str, category: str):
    """Add or update a custom merchant mapping. Persists to JSON file."""
    customs = _load_custom_merchants()
    customs[keyword.lower().strip()] = category
    _save_custom_merchants(customs)


def delete_custom_merchant(keyword: str):
    """Remove a custom merchant mapping."""
    customs = _load_custom_merchants()
    key = keyword.lower().strip()
    if key in customs:
        del customs[key]
        _save_custom_merchants(customs)


def is_custom_merchant(keyword: str) -> bool:
    """Check if a keyword exists in custom merchants (not defaults)."""
    customs = _load_custom_merchants()
    return keyword.lower().strip() in customs


def guess_category(merchant_name: str) -> str:
    """Match merchant to budget category.

    Matching rules:
    1. Custom merchants are checked first (higher priority).
    2. Then default MERCHANT_CATEGORIES.
    3. Within each dict, keywords are tried **longest-first** so that
       specific patterns like "google *lucky defense" beat shorter ones.
    4. Keywords containing ".*" are matched with ``re.search``; all others
       use plain ``in`` substring matching.
    5. Both keyword and description are lowercased before comparison.
    6. Multiple whitespace in the description is collapsed to single spaces
       so "FREEDOM          MTG" still matches keyword "freedom mtg".
    """
    name_lower = merchant_name.lower()
    # Collapse runs of whitespace so "FREEDOM          MTG" → "freedom mtg"
    name_lower = re.sub(r"\s+", " ", name_lower).strip()

    # Check custom merchants first (higher priority), then defaults
    for source in (_load_custom_merchants(), MERCHANT_CATEGORIES):
        # Sort by keyword length descending → longest match wins
        sorted_items = sorted(source.items(), key=lambda kv: len(kv[0]), reverse=True)
        for keyword, category in sorted_items:
            if ".*" in keyword:
                # Regex match for compound patterns like "wal-mart.*gas"
                if re.search(keyword, name_lower):
                    return category
            else:
                if keyword in name_lower:
                    return category

    return "misc"
