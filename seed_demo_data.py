#!/usr/bin/env python3
"""
seed_demo_data.py — Fill database with realistic FAKE demo data.

For screenshots and videos only. NO personal or location-specific data.
Clears all existing data before seeding.

Usage:
    python seed_demo_data.py          # interactive confirmation
    python seed_demo_data.py --force  # skip confirmation
"""

import sys
import os
from datetime import date, datetime, timedelta

# Ensure project root is importable
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import init_db, get_session, InventoryItem, MealPlan, Transaction


# ── Fridge Inventory ─────────────────────────────────────────────

def seed_inventory(session):
    """Korean-American family fridge, freezer, and pantry."""
    today = date(2026, 3, 13)

    items = [
        # ── Fridge ──
        dict(name="두부", name_en="Tofu", quantity=2, unit="개",
             location="fridge", added_date=today - timedelta(days=2),
             expiry_date=today + timedelta(days=5)),
        dict(name="양파", name_en="Onion", quantity=3, unit="개",
             location="fridge", added_date=today - timedelta(days=4),
             expiry_date=today + timedelta(days=10)),
        dict(name="당근", name_en="Carrot", quantity=2, unit="개",
             location="fridge", added_date=today - timedelta(days=4),
             expiry_date=today + timedelta(days=12)),
        dict(name="계란", name_en="Eggs", quantity=1, unit="판",
             location="fridge", added_date=today - timedelta(days=1),
             expiry_date=today + timedelta(days=20)),
        dict(name="우유", name_en="Milk", quantity=1, unit="통",
             location="fridge", added_date=today - timedelta(days=3),
             expiry_date=today + timedelta(days=7)),
        dict(name="김치", name_en="Kimchi", quantity=0.5, unit="포기",
             location="fridge", added_date=today - timedelta(days=5),
             expiry_date=today + timedelta(days=30)),
        dict(name="대파", name_en="Green Onion", quantity=1, unit="단",
             location="fridge", added_date=today - timedelta(days=2),
             expiry_date=today + timedelta(days=5)),
        dict(name="버섯", name_en="Mushroom", quantity=1, unit="팩",
             location="fridge", added_date=today - timedelta(days=1),
             expiry_date=today + timedelta(days=4)),
        dict(name="피망", name_en="Bell Pepper", quantity=2, unit="개",
             location="fridge", added_date=today - timedelta(days=3),
             expiry_date=today + timedelta(days=6)),
        dict(name="소고기", name_en="Beef", quantity=300, unit="g",
             location="fridge", added_date=today,
             expiry_date=today + timedelta(days=3)),

        # ── Freezer ──
        dict(name="삼겹살", name_en="Pork Belly", quantity=2, unit="팩",
             location="freezer", added_date=today - timedelta(days=7),
             expiry_date=today + timedelta(days=60)),
        dict(name="냉동만두", name_en="Frozen Dumplings", quantity=1, unit="봉",
             location="freezer", added_date=today - timedelta(days=10),
             expiry_date=today + timedelta(days=90)),
        dict(name="닭가슴살", name_en="Chicken Breast", quantity=3, unit="팩",
             location="freezer", added_date=today - timedelta(days=5),
             expiry_date=today + timedelta(days=45)),
        dict(name="냉동 블루베리", name_en="Frozen Blueberries", quantity=1, unit="봉",
             location="freezer", added_date=today - timedelta(days=14),
             expiry_date=today + timedelta(days=120)),

        # ── Pantry ──
        dict(name="라면", name_en="Ramen", quantity=5, unit="개",
             location="pantry", added_date=today - timedelta(days=10),
             expiry_date=today + timedelta(days=180)),
        dict(name="파스타면", name_en="Pasta", quantity=2, unit="봉",
             location="pantry", added_date=today - timedelta(days=14),
             expiry_date=today + timedelta(days=365)),
        dict(name="참치캔", name_en="Canned Tuna", quantity=3, unit="개",
             location="pantry", added_date=today - timedelta(days=20),
             expiry_date=today + timedelta(days=365)),
        dict(name="김", name_en="Dried Seaweed", quantity=10, unit="장",
             location="pantry", added_date=today - timedelta(days=7),
             expiry_date=today + timedelta(days=180)),
    ]

    for item_data in items:
        session.add(InventoryItem(**item_data))
    session.commit()
    print(f"  Inventory: {len(items)} items (fridge/freezer/pantry)")


# ── Transactions ─────────────────────────────────────────────────

def seed_transactions(session):
    """~50 transactions across March 2026."""

    # Helper to shorten transaction dicts
    def tx(day, amount, store, category, card="Debit", desc=None):
        return dict(
            date=date(2026, 3, day),
            amount=amount,
            store=store,
            category=category,
            card=card,
            description=desc,
            created_at=datetime(2026, 3, day, 12, 0),
        )

    # Cafeteria helper — one entry per weekday
    def cafeteria(days, card="Card A"):
        return [tx(d, 12.25, "Company Cafeteria", "work_meals", card) for d in days]

    transactions = [
        # ── Week 1: March 2–6 ──
        tx(1, 18.00,  "Netflix",              "subscriptions", "Debit"),
        tx(2, 187.50, "Costco",               "groceries",     "Card A"),
        tx(3, 45.20,  "Walmart",              "groceries",     "Card A"),
        tx(3, 28.50,  "DoorDash",             "dining_out",    "Card A"),
        *cafeteria([2, 3, 4, 5, 6]),
        tx(4, 35.00,  "Gas Station",          "gas",           "Debit"),
        tx(5, 42.99,  "Amazon",               "shopping_amazon", "Card B"),

        # ── Week 2: March 9–13 ──
        tx(9,  65.30,  "Asian Market",         "groceries",     "Debit"),
        tx(10, 38.50,  "Korean Restaurant",    "dining_out",    "Card A"),
        tx(10, 14.03,  "Spotify",              "subscriptions", "Debit"),
        tx(11, 52.10,  "Walmart",              "groceries",     "Debit"),
        tx(11, 22.50,  "CVS",                  "misc",          "Debit"),
        *cafeteria([9, 10, 11, 12, 13]),
        tx(12, 31.99,  "Target",               "misc",          "Card B"),

        # ── Week 3: March 16–20 ──
        tx(15, 22.99,  "YouTube Premium",      "subscriptions", "Debit"),
        tx(16, 78.40,  "Walmart",              "groceries",     "Card A"),
        tx(17, 24.80,  "Burger Place",         "dining_out",    "Card A"),
        *cafeteria([16, 17, 18, 19]),
        tx(18, 18.99,  "Amazon",               "shopping_amazon", "Card B"),
        tx(19, 32.00,  "Gas Station",          "gas",           "Debit"),
        tx(20, 6.75,   "Coffee Shop",          "dining_out",    "Debit"),

        # ── Week 4: March 23–27 ──
        tx(23, 156.80, "Costco",               "groceries",     "Card A"),
        tx(24, 42.15,  "Grocery Store",        "groceries",     "Debit"),
        tx(24, 32.00,  "Pizza Place",          "dining_out",    "Card A"),
        *cafeteria([23, 24, 25, 26, 27]),
        tx(25, 29.99,  "Amazon",               "shopping_amazon", "Card B"),
        tx(25, 15.75,  "Drugstore",            "misc",          "Debit"),
        tx(26, 38.50,  "Gas Station",          "gas",           "Debit"),
        tx(27, 12.99,  "Bookstore",            "misc",          "Debit"),
        tx(27, 5.50,   "Coffee Shop",          "dining_out",    "Debit"),

        # ── Weekend / end of month ──
        tx(28, 67.30,  "Walmart",              "groceries",     "Card A"),
        tx(28, 52.40,  "Korean BBQ",           "dining_out",    "Card A"),
        tx(29, 25.00,  "Kids Activity Center", "misc",          "Debit"),
        tx(30, 34.00,  "Gas Station",          "gas",           "Debit"),
        tx(1,  20.00,  "Claude AI",            "subscriptions", "Debit"),
    ]

    for t in transactions:
        session.add(Transaction(**t))
    session.commit()

    # Summary by category
    totals = {}
    for t in transactions:
        cat = t["category"]
        totals[cat] = totals.get(cat, 0) + t["amount"]

    print(f"  Transactions: {len(transactions)} entries")
    for cat, total in sorted(totals.items()):
        print(f"    {cat:20s} ${total:>8.2f}")
    print(f"    {'TOTAL':20s} ${sum(totals.values()):>8.2f}")


# ── Main ─────────────────────────────────────────────────────────

def main():
    if "--force" not in sys.argv:
        print("WARNING: This will CLEAR all existing data and insert demo data.")
        print("         Use --force to skip this prompt.\n")
        confirm = input("Continue? (yes/no): ").strip().lower()
        if confirm != "yes":
            print("Cancelled.")
            return

    init_db()
    session = get_session()

    # Clear everything
    session.query(Transaction).delete()
    session.query(InventoryItem).delete()
    session.query(MealPlan).delete()
    session.commit()
    print("\nCleared existing data.\n")

    print("Seeding demo data...")
    seed_inventory(session)
    seed_transactions(session)

    print("\nDone! Database ready for screenshots.")
    session.close()


if __name__ == "__main__":
    main()
