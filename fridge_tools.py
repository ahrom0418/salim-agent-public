import json
from datetime import date, datetime
from database import get_session, InventoryItem, MealPlan


def add_inventory(items: list[dict]) -> str:
    """Add food items to inventory. Each item: {name, quantity?, unit?, location?, name_en?}"""
    session = get_session()
    added = []
    try:
        for item in items:
            name = item["name"]
            # Check if item already exists at same location
            existing = session.query(InventoryItem).filter_by(
                name=name, location=item.get("location", "fridge")
            ).first()
            if existing:
                existing.quantity += item.get("quantity", 1)
                added.append(f"{name} (수량 업데이트: {existing.quantity}{existing.unit})")
            else:
                inv = InventoryItem(
                    name=name,
                    name_en=item.get("name_en"),
                    quantity=item.get("quantity", 1),
                    unit=item.get("unit", "개"),
                    location=item.get("location", "fridge"),
                    added_date=date.today(),
                    expiry_date=None,
                )
                session.add(inv)
                added.append(f"{name} {inv.quantity}{inv.unit}")
        session.commit()
    finally:
        session.close()
    return f"추가 완료! ({len(added)}개): " + ", ".join(added)


def get_inventory(location: str = "all") -> str:
    """Get current inventory. location: fridge|freezer|pantry|all"""
    session = get_session()
    try:
        if location == "all":
            items = session.query(InventoryItem).all()
        else:
            items = session.query(InventoryItem).filter_by(location=location).all()

        if not items:
            return "등록된 재료가 없어요. 냉장고에 뭐 있는지 알려주세요!"

        result = []
        by_location = {}
        for item in items:
            loc = item.location
            if loc not in by_location:
                by_location[loc] = []
            by_location[loc].append(item)

        loc_names = {"fridge": "🧊 냉장실", "freezer": "❄️ 냉동실", "pantry": "🏠 팬트리"}
        for loc in ["fridge", "freezer", "pantry"]:
            if loc in by_location:
                result.append(f"\n{loc_names.get(loc, loc)}:")
                for item in by_location[loc]:
                    en = f" ({item.name_en})" if item.name_en else ""
                    result.append(f"  - {item.name}{en}: {item.quantity}{item.unit}")
    finally:
        session.close()
    return "\n".join(result)


def remove_inventory(items: list[dict]) -> str:
    """Remove or reduce items. Each item: {name, quantity?}"""
    session = get_session()
    removed = []
    try:
        for item in items:
            name = item["name"]
            qty_to_remove = item.get("quantity")
            found = session.query(InventoryItem).filter_by(name=name).first()
            if found:
                if qty_to_remove is None or qty_to_remove >= found.quantity:
                    session.delete(found)
                    removed.append(f"{name} (전부 사용)")
                else:
                    found.quantity -= qty_to_remove
                    removed.append(f"{name} ({qty_to_remove}{found.unit} 사용, 남은 수량: {found.quantity}{found.unit})")
            else:
                removed.append(f"{name} (재고에 없음)")
        session.commit()
    finally:
        session.close()
    return "재료 업데이트: " + ", ".join(removed)


def update_inventory(items: list[dict]) -> str:
    """Update existing items. Each item: {name, quantity, unit?, location?}"""
    session = get_session()
    updated = []
    try:
        for item in items:
            name = item["name"]
            found = session.query(InventoryItem).filter_by(name=name).first()
            if found:
                found.quantity = item["quantity"]
                if "unit" in item:
                    found.unit = item["unit"]
                if "location" in item:
                    found.location = item["location"]
                updated.append(f"{name} → {found.quantity}{found.unit}")
            else:
                updated.append(f"{name} (재고에 없음)")
        session.commit()
    finally:
        session.close()
    return "업데이트 완료: " + ", ".join(updated)


def save_meal_plan(plan_json: str, grocery_list_json: str = None) -> int:
    """Save a meal plan to the database. Returns the plan ID."""
    session = get_session()
    try:
        # Find current week's Monday
        today = date.today()
        monday = today
        while monday.weekday() != 0:
            from datetime import timedelta
            monday -= timedelta(days=1)

        # Remove existing plan for this week
        existing = session.query(MealPlan).filter_by(week_start=monday).first()
        if existing:
            session.delete(existing)

        plan = MealPlan(
            week_start=monday,
            plan_json=plan_json,
            grocery_list_json=grocery_list_json,
            created_at=datetime.now(),
        )
        session.add(plan)
        session.commit()
        plan_id = plan.id
    finally:
        session.close()
    return plan_id


def get_meal_plan() -> str:
    """Get current week's meal plan."""
    session = get_session()
    try:
        today = date.today()
        monday = today
        while monday.weekday() != 0:
            from datetime import timedelta
            monday -= timedelta(days=1)

        plan = session.query(MealPlan).filter_by(week_start=monday).first()
        if not plan:
            return "아직 이번주 식단이 없어요. 만들어드릴까요?"
        return plan.plan_json
    finally:
        session.close()


def get_grocery_list() -> str:
    """Get grocery list from current meal plan."""
    session = get_session()
    try:
        today = date.today()
        monday = today
        while monday.weekday() != 0:
            from datetime import timedelta
            monday -= timedelta(days=1)

        plan = session.query(MealPlan).filter_by(week_start=monday).first()
        if not plan:
            return "먼저 식단을 만들어주세요"
        if not plan.grocery_list_json:
            return "이번주 식단에 장보기 목록이 아직 없어요."
        return plan.grocery_list_json
    finally:
        session.close()


def has_current_meal_plan() -> bool:
    """Check if a meal plan exists for the current week."""
    session = get_session()
    try:
        today = date.today()
        monday = today
        while monday.weekday() != 0:
            from datetime import timedelta
            monday -= timedelta(days=1)
        plan = session.query(MealPlan).filter_by(week_start=monday).first()
        return plan is not None
    finally:
        session.close()


def format_grocery_for_phone(grocery_text: str) -> str:
    """Reformat a grocery list into phone-friendly checklist with emoji categories."""
    import re

    # Category emoji mapping
    category_emojis = {
        "produce": "🥬 채소/과일 (Produce)",
        "채소": "🥬 채소/과일",
        "과일": "🍎 과일 (Fruit)",
        "protein": "🥩 단백질 (Protein)",
        "단백질": "🥩 단백질",
        "meat": "🥩 고기 (Meat)",
        "고기": "🥩 고기",
        "seafood": "🐟 해산물 (Seafood)",
        "해산물": "🐟 해산물",
        "dairy": "🥛 유제품 (Dairy)",
        "유제품": "🥛 유제품",
        "frozen": "❄️ 냉동 (Frozen)",
        "냉동": "❄️ 냉동",
        "korean": "🇰🇷 한국 식재료",
        "asian": "🇰🇷 아시안 식재료",
        "한국": "🇰🇷 한국 식재료",
        "기타": "📦 기타 (Other)",
        "other": "📦 기타 (Other)",
        "grain": "🌾 곡물 (Grains)",
        "곡물": "🌾 곡물",
        "condiment": "🧂 양념 (Condiments)",
        "양념": "🧂 양념",
        "snack": "🍪 간식 (Snacks)",
        "간식": "🍪 간식",
        "beverage": "🥤 음료 (Beverages)",
        "음료": "🥤 음료",
    }

    lines = grocery_text.strip().split("\n")
    result = []
    current_category = None

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        # Detect category headers (## Header, ### Header, **Header**)
        header_match = re.match(r'^#{1,4}\s+(.+)', stripped)
        bold_match = re.match(r'^\*\*(.+?)\*\*', stripped)

        if header_match or bold_match:
            header_text = (header_match.group(1) if header_match else bold_match.group(1)).strip()
            # Find matching emoji category
            matched = False
            for key, emoji_label in category_emojis.items():
                if key.lower() in header_text.lower():
                    current_category = emoji_label
                    matched = True
                    break
            if not matched:
                current_category = f"📋 {header_text}"
            result.append(f"\n{current_category}")
            continue

        # Detect list items (- item, * item, or just item text)
        item_match = re.match(r'^[-*•]\s+(.+)', stripped)
        if item_match:
            item_text = item_match.group(1).strip()
            # Remove any existing checkboxes
            item_text = re.sub(r'^\[[ x]\]\s*', '', item_text)
            result.append(f"  □ {item_text}")
        elif stripped and not stripped.startswith("#") and not stripped.startswith("**"):
            # Plain text line that looks like an item
            if current_category and not stripped.startswith("---"):
                result.append(f"  □ {stripped}")

    if not result:
        # Fallback: just add checkboxes to every non-empty line
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                result.append(f"□ {stripped}")

    today = date.today()
    header = f"🛒 장보기 리스트 ({today.month}/{today.day})\n{'=' * 30}"
    return header + "\n" + "\n".join(result) + "\n"
