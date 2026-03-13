"""Tool implementations for 돈 지킴이 (Money Guardian)."""

import os
from datetime import datetime, date, timedelta
from sqlalchemy import func
import yaml

from database import get_session, Transaction, init_db
from merchants import guess_category

CONFIG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config")

# Card display names
CARD_NAMES = {
    "card_a": "Card A (Rewards)",
    "card_b": "Card B (Travel)",
    "card_c": "Card C (Cashback)",
    "card_d": "Card D (Store Credit)",
    "card_e": "Card E (Points)",
    "card_f": "Card F (Miles)",
    "card_g": "Card G",
    "debit": "Debit Card",
    "cash": "Cash",
}

# Cards actively used for points — pay off weekly to prevent balance growth
WEEKLY_PAYOFF_CARDS = {"card_a", "card_b"}

# Cards that should NOT get new charges (paying off, no new spending)
STOP_USING_CARDS = set()  # Currently none — Card A & Card B moved to weekly payoff

# ── Account definitions for import ──
# type: "checking" or "credit_card"
# card_key: which card to assign to imported transactions (credit cards only)
ACCOUNTS = {
    "checking_1": {
        "name": "Checking Account 1 — Primary",
        "type": "checking",
        "card_key": "debit",
    },
    "checking_joint": {
        "name": "Checking Account (Joint) — 공동/고정비",
        "type": "checking",
        "card_key": "debit",
    },
    "checking_2": {
        "name": "Checking Account 2",
        "type": "checking",
        "card_key": "debit",
    },
    "card_a_account": {
        "name": "Card A (Rewards)",
        "type": "credit_card",
        "card_key": "card_a",
    },
    "card_b_account": {
        "name": "Card B (Travel)",
        "type": "credit_card",
        "card_key": "card_b",
    },
    "card_c_account": {
        "name": "Card C (Cashback)",
        "type": "credit_card",
        "card_key": "card_c",
    },
    "card_d_account": {
        "name": "Card D (Store Credit)",
        "type": "credit_card",
        "card_key": "card_d",
    },
    "card_e_account": {
        "name": "Card E (Points)",
        "type": "credit_card",
        "card_key": "card_e",
    },
    "card_f_account": {
        "name": "Card F (Miles)",
        "type": "credit_card",
        "card_key": "card_f",
    },
    "card_g_account": {
        "name": "Card G",
        "type": "credit_card",
        "card_key": "card_g",
    },
}

# Keywords to detect inter-account transfers in checking CSVs
_TRANSFER_KEYWORDS = [
    "online transfer to chk",
    "online transfer from chk",
    "transfer to chk",
    "transfer from chk",
    "online transfer to sav",
    "online transfer from sav",
    "credit crd",
    "payment to card",
    "zelle",
]

# Keywords to detect payroll deposits in checking CSVs
_PAYROLL_KEYWORDS = [
    "direct dep",
    "payroll",
    "ach deposit",
]


def _load_budget_targets():
    """Load budget targets from config/budget_targets.yaml."""
    path = os.path.join(CONFIG_DIR, "budget_targets.yaml")
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _get_month_spending(session, year, month):
    """Get spending totals by category for a given month."""
    from sqlalchemy import extract
    rows = (
        session.query(Transaction.category, func.sum(Transaction.amount))
        .filter(extract("year", Transaction.date) == year)
        .filter(extract("month", Transaction.date) == month)
        .group_by(Transaction.category)
        .all()
    )
    return {cat: total for cat, total in rows}


def _get_month_spending_by_card(session, year, month):
    """Get spending totals by card for a given month."""
    from sqlalchemy import extract
    rows = (
        session.query(Transaction.card, func.sum(Transaction.amount), func.count(Transaction.id))
        .filter(extract("year", Transaction.date) == year)
        .filter(extract("month", Transaction.date) == month)
        .filter(Transaction.card.isnot(None))
        .group_by(Transaction.card)
        .all()
    )
    return {card: (total, count) for card, total, count in rows}


def _get_month_total(session, year, month):
    """Get total spending for a given month."""
    from sqlalchemy import extract
    result = (
        session.query(func.sum(Transaction.amount))
        .filter(extract("year", Transaction.date) == year)
        .filter(extract("month", Transaction.date) == month)
        .scalar()
    )
    return result or 0.0


def _match_fixed_payments(session, year, month):
    """Match fixed expense config items to actual transactions this month.

    Returns a dict keyed by (yaml_group, item_index) → {amount_paid, matched_txns}
    so the dashboard can show ✅/❌ per line item.
    """
    from sqlalchemy import extract

    config = _load_budget_targets()

    FIXED_GROUPS = [
        "fixed_loans", "card_minimums", "utilities",
        "insurance", "childcare", "subscriptions", "home_services",
    ]

    # Load all transactions for the month (once, not per item)
    month_txns = (
        session.query(Transaction)
        .filter(extract("year", Transaction.date) == year)
        .filter(extract("month", Transaction.date) == month)
        .all()
    )

    results = {}

    for group_key in FIXED_GROUPS:
        items = config.get(group_key, [])
        for idx, item in enumerate(items):
            keywords = item.get("match_keywords", [])
            if not keywords:
                results[(group_key, idx)] = {"amount_paid": 0.0, "matched": False}
                continue

            # Find transactions whose store name matches any keyword
            # Collapse whitespace so "FREEDOM          MTG" matches "freedom mtg"
            import re as _re
            total_paid = 0.0
            found = False
            for txn in month_txns:
                store_lower = _re.sub(r"\s+", " ", (txn.store or "").lower()).strip()
                for kw in keywords:
                    if kw.lower() in store_lower:
                        total_paid += txn.amount
                        found = True
                        break  # Don't double-count same txn for same item

            results[(group_key, idx)] = {"amount_paid": total_paid, "matched": found}

    return results


# --- Category display names ---
# Fixed expense categories (not tracked with progress bars)
FIXED_CATEGORY_NAMES = {
    "mortgage_loans": "모기지/대출",
    "card_payments": "카드 결제",
    "utilities": "공과금",
    "insurance": "보험",
    "childcare": "육아",
    "subscriptions": "구독 서비스",
    "home_services": "홈서비스",
}

# Variable expense categories (tracked with budget progress bars)
VARIABLE_CATEGORY_NAMES = {
    "groceries": "식료품",
    "work_meals": "직장 점심",
    "dining_out": "외식/배달",
    "shopping_amazon": "Amazon",
    "gas": "주유",
    "personal": "개인 지출",
    "misc": "기타",
}

# All categories combined
CATEGORY_NAMES = {**FIXED_CATEGORY_NAMES, **VARIABLE_CATEGORY_NAMES}

# Grouped choices for dropdowns: list of (display_label, internal_key)
CATEGORY_CHOICES_GROUPED = (
    [("── 고정비 ──", "_header_fixed")]
    + [(v, k) for k, v in FIXED_CATEGORY_NAMES.items()]
    + [("── 변동비 ──", "_header_variable")]
    + [(v, k) for k, v in VARIABLE_CATEGORY_NAMES.items()]
)


def log_transaction(date_str: str, amount: float, store: str,
                    category: str = None, description: str = None,
                    card: str = None) -> str:
    """Save a spending transaction to the database.

    Returns confirmation with budget impact for the category.
    """
    init_db()
    session = get_session()
    try:
        if not category:
            category = guess_category(store)

        txn_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        txn = Transaction(
            date=txn_date,
            amount=amount,
            store=store,
            category=category,
            description=description,
            card=card,
        )
        session.add(txn)
        session.commit()

        # Calculate budget impact for this category this month
        config = _load_budget_targets()
        budget_info = config.get("monthly_budgets", {}).get(category, {})
        monthly_budget = budget_info.get("target", 0)

        month_spending = _get_month_spending(session, txn_date.year, txn_date.month)
        cat_total = month_spending.get(category, 0.0)

        cat_name = CATEGORY_NAMES.get(category, category)
        card_display = CARD_NAMES.get(card, card) if card else None

        # Build response
        lines = []
        card_note = f" [{card_display}]" if card_display else ""
        lines.append(f"✅ {store} ${amount:.2f} 저장!{card_note} ({cat_name})")

        if monthly_budget > 0:
            pct = (cat_total / monthly_budget) * 100
            status = ""
            if pct >= 100:
                status = " 🚨 예산 초과!"
            elif pct >= 80:
                status = " ⚠️ 주의!"
            lines.append(
                f"이번 달 {cat_name}: ${cat_total:.2f} / ${monthly_budget:.0f} ({pct:.0f}%){status}"
            )
        elif monthly_budget == 0:
            lines.append(
                f"🚨 {cat_name} 예산은 $0이에요! 이번 달 사용: ${cat_total:.2f}"
            )

        # Warn if charging to a card that should be stopped
        if card and card in STOP_USING_CARDS:
            lines.append(
                f"\n⚠️ {card_display}에 새로 결제했어요! "
                f"이 카드는 갚아야 할 카드인데 새로 충전하면 이자만 더 늘어나요. "
                f"다른 카드나 체크카드 쓸 수 있어요?"
            )

        # Track weekly payoff cards — remind about weekly settlement
        if card and card in WEEKLY_PAYOFF_CARDS:
            # Check this week's total on this card
            monday = (txn_date - timedelta(days=txn_date.weekday()))
            week_total = (
                session.query(func.sum(Transaction.amount))
                .filter(Transaction.card == card)
                .filter(Transaction.date >= monday)
                .filter(Transaction.date <= txn_date)
                .scalar()
            ) or 0.0
            lines.append(
                f"\n📌 {card_display} — 주간 정산 필요 카드"
                f"\n   이번 주 신규: ${week_total:.2f} → 일요일에 ${week_total:.2f} 갚기"
            )

        # Note if card not specified
        if not card:
            lines.append("\n💳 어떤 카드로 결제했는지 알려주시면 카드별 추적이 가능해요!")

        return "\n".join(lines)
    finally:
        session.close()


def log_multiple_transactions(transactions: list) -> str:
    """Save multiple transactions at once.

    Each item: {date, amount, store, category?, description?, card?}
    Returns summary by category.
    """
    init_db()
    session = get_session()
    try:
        saved_count = 0
        category_totals = {}
        stop_card_charges = {}
        weekly_payoff_charges = {}

        for txn_data in transactions:
            category = txn_data.get("category") or guess_category(txn_data["store"])
            card = txn_data.get("card")
            txn_date = datetime.strptime(txn_data["date"], "%Y-%m-%d").date()

            txn = Transaction(
                date=txn_date,
                amount=txn_data["amount"],
                store=txn_data["store"],
                category=category,
                description=txn_data.get("description"),
                card=card,
            )
            session.add(txn)
            saved_count += 1

            cat_name = CATEGORY_NAMES.get(category, category)
            category_totals[cat_name] = category_totals.get(cat_name, 0) + txn_data["amount"]

            if card and card in STOP_USING_CARDS:
                card_display = CARD_NAMES.get(card, card)
                stop_card_charges[card_display] = (
                    stop_card_charges.get(card_display, 0) + txn_data["amount"]
                )

            if card and card in WEEKLY_PAYOFF_CARDS:
                card_display = CARD_NAMES.get(card, card)
                weekly_payoff_charges[card_display] = (
                    weekly_payoff_charges.get(card_display, 0) + txn_data["amount"]
                )

        session.commit()

        # Build summary
        lines = [f"✅ {saved_count}건 저장 완료!"]
        for cat_name, total in sorted(category_totals.items()):
            lines.append(f"  • {cat_name}: ${total:.2f}")

        grand_total = sum(category_totals.values())
        lines.append(f"  합계: ${grand_total:.2f}")

        # Warn about stop-using cards
        for card_display, total in stop_card_charges.items():
            lines.append(
                f"\n⚠️ {card_display}에 ${total:.2f} 신규 결제! "
                f"이 카드는 갚아야 할 카드예요. 체크카드나 다른 카드를 써주세요."
            )

        # Note weekly payoff card charges
        for card_display, total in weekly_payoff_charges.items():
            lines.append(
                f"\n📌 {card_display}: ${total:.2f} 신규 결제 — 주간 정산 필요"
            )

        return "\n".join(lines)
    finally:
        session.close()


def _get_weekly_store_breakdown(session, start_date, end_date):
    """Get per-category store-level breakdown for a date range."""
    txns = (
        session.query(Transaction)
        .filter(Transaction.date >= start_date)
        .filter(Transaction.date <= end_date)
        .order_by(Transaction.category, Transaction.store)
        .all()
    )
    # Build: {category: {store: total_amount}}
    breakdown = {}
    for txn in txns:
        cat = txn.category
        store = txn.store
        if cat not in breakdown:
            breakdown[cat] = {}
        breakdown[cat][store] = breakdown[cat].get(store, 0) + txn.amount
    return breakdown


def get_spending_summary(period: str) -> str:
    """Get real spending data from the database for a time period.

    period: "today" | "this_week" | "this_month" | "last_month"
    For "this_week", returns enhanced view with store-level breakdown and
    weekly budget comparison.
    """
    init_db()
    session = get_session()
    try:
        today = date.today()

        if period == "today":
            start_date = today
            end_date = today
            period_label = f"오늘 ({today.strftime('%m/%d')})"
        elif period == "this_week":
            start_date = today - timedelta(days=today.weekday())  # Monday
            end_date = today
            period_label = f"이번 주 ({start_date.strftime('%m/%d')} ~ {end_date.strftime('%m/%d')})"
        elif period == "this_month":
            start_date = today.replace(day=1)
            end_date = today
            period_label = f"이번 달 ({today.strftime('%Y년 %m월')})"
        elif period == "last_month":
            first_of_this_month = today.replace(day=1)
            end_date = first_of_this_month - timedelta(days=1)
            start_date = end_date.replace(day=1)
            period_label = f"지난 달 ({end_date.strftime('%Y년 %m월')})"
        else:
            return f"알 수 없는 기간: {period}"

        rows = (
            session.query(
                Transaction.category,
                func.sum(Transaction.amount),
                func.count(Transaction.id),
            )
            .filter(Transaction.date >= start_date)
            .filter(Transaction.date <= end_date)
            .group_by(Transaction.category)
            .all()
        )

        if not rows:
            return f"📊 {period_label}\n아직 기록된 지출이 없어요."

        # --- Enhanced weekly view ---
        if period == "this_week":
            return _build_weekly_summary(session, start_date, end_date, period_label, rows)

        # --- Standard view for other periods ---
        lines = [f"📊 {period_label} 지출 현황"]
        grand_total = 0.0
        for cat, total, count in sorted(rows, key=lambda r: r[1], reverse=True):
            cat_name = CATEGORY_NAMES.get(cat, cat)
            lines.append(f"  • {cat_name}: ${total:.2f} ({count}건)")
            grand_total += total

        lines.append(f"\n  총 지출: ${grand_total:.2f}")
        return "\n".join(lines)
    finally:
        session.close()


def _build_weekly_summary(session, start_date, end_date, period_label, category_rows):
    """Build enhanced weekly summary with store breakdown + budget comparison."""
    config = _load_budget_targets()
    weekly_budgets = config.get("weekly_overrides", {})
    store_breakdown = _get_weekly_store_breakdown(session, start_date, end_date)

    lines = [f"📊 {period_label} 지출 현황\n"]

    grand_total = 0.0
    cat_totals = {}  # for budget comparison section

    # Part 1: Category breakdown with stores
    for cat, total, count in sorted(category_rows, key=lambda r: r[1], reverse=True):
        cat_name = CATEGORY_NAMES.get(cat, cat)
        stores = store_breakdown.get(cat, {})

        # Build store detail string
        store_parts = []
        for store_name, store_total in sorted(stores.items(), key=lambda x: x[1], reverse=True):
            # Show cents only if not a round dollar amount
            if store_total == int(store_total):
                store_parts.append(f"{store_name} ${store_total:.0f}")
            else:
                store_parts.append(f"{store_name} ${store_total:.2f}")
        store_detail = f" ({', '.join(store_parts)})" if store_parts else ""

        lines.append(f"  {cat_name}: ${total:.2f}{store_detail}")
        grand_total += total
        cat_totals[cat] = total

    lines.append(f"  {'─' * 30}")
    lines.append(f"  총 지출: ${grand_total:.2f}")

    # Part 2: Weekly budget comparison
    if weekly_budgets:
        lines.append(f"\n📋 주간 예산 대비:")
        for cat, weekly_target in weekly_budgets.items():
            spent = cat_totals.get(cat, 0.0)
            if spent == 0 and weekly_target == 0:
                continue
            cat_name = CATEGORY_NAMES.get(cat, cat)
            pct = (spent / weekly_target * 100) if weekly_target > 0 else (100 if spent > 0 else 0)

            if pct >= 100:
                indicator = "🚨 초과!"
            elif pct >= 80:
                indicator = "⚠️"
            elif pct >= 70:
                indicator = "🟡"
            else:
                indicator = "✅"

            lines.append(
                f"  {cat_name}: ${spent:.0f} / ${weekly_target} ({pct:.0f}%) {indicator}"
            )

    return "\n".join(lines)


def get_budget_status(full: bool = False) -> str:
    """Compare budget plan (from config) against actual spending (from database).

    full=False (default): Show only 🛒 변동비 with budget vs actual.
    full=True: Show ALL expense groups (fixed + variable) with emoji headers.
    """
    init_db()
    session = get_session()
    try:
        config = _load_budget_targets()
        today = date.today()
        month_spending = _get_month_spending(session, today.year, today.month)

        lines = []

        # ── Full view: show all fixed expense groups first ──
        if full:
            FIXED_GROUPS = [
                ("🏠 필수 고정비 (협상 불가)", "fixed_loans"),
                ("💳 카드 최소 결제", "card_minimums"),
                ("⚡ 공과금", "utilities"),
                ("🛡️ 보험", "insurance"),
                ("👶 육아", "childcare"),
                ("📱 구독 서비스", "subscriptions"),
                ("🏡 홈서비스", "home_services"),
            ]

            lines.append(f"📊 {today.strftime('%Y년 %m월')} 전체 예산 현황\n")
            grand_fixed_total = 0

            for header, key in FIXED_GROUPS:
                items = config.get(key, [])
                if not items:
                    continue
                group_total = sum(item.get("amount", 0) for item in items)
                grand_fixed_total += group_total

                lines.append(f"\n{header}")
                for item in items:
                    name = item.get("name", "")
                    amount = item.get("amount", 0)
                    lines.append(f"  {name}: ${amount:,.0f}")
                lines.append(f"  소계: ${group_total:,.0f}")

            lines.append(f"\n{'─' * 40}")
            lines.append(f"고정비 합계: ${grand_fixed_total:,.0f}\n")
        else:
            lines.append(f"📊 {today.strftime('%Y년 %m월')} 예산 현황\n")

        # ── Variable spending section (always shown) ──
        if full:
            lines.append("🛒 변동비 (엄격 통제)\n")

        budget_categories = config.get("monthly_budgets", {})
        lines.append(f"{'카테고리':<14} {'예산':>7} {'사용':>8} {'남은':>8} {'%':>6}")
        lines.append("-" * 48)

        total_budget = 0
        total_spent = 0.0

        for cat, limits in budget_categories.items():
            monthly = limits.get("target", 0)
            spent = month_spending.get(cat, 0.0)
            remaining = monthly - spent
            pct = (spent / monthly * 100) if monthly > 0 else (100 if spent > 0 else 0)

            cat_name = CATEGORY_NAMES.get(cat, cat)

            if monthly == 0 and spent > 0:
                indicator = "🚨"
            elif pct >= 100:
                indicator = "🚨"
            elif pct >= 80:
                indicator = "⚠️"
            elif pct >= 70:
                indicator = "🟡"
            else:
                indicator = "✅"

            lines.append(
                f"{indicator} {cat_name:<12} ${monthly:>5.0f}  ${spent:>7.2f}  ${remaining:>7.2f}  {pct:>5.0f}%"
            )
            total_budget += monthly
            total_spent += spent

        lines.append("-" * 48)
        total_remaining = total_budget - total_spent
        total_pct = (total_spent / total_budget * 100) if total_budget > 0 else 0
        lines.append(
            f"   {'합계':<12} ${total_budget:>5.0f}  ${total_spent:>7.2f}  ${total_remaining:>7.2f}  {total_pct:>5.0f}%"
        )

        # Full view: show grand total
        if full:
            income = config.get("income", {}).get("total", 0)
            grand_fixed_total = sum(
                sum(item.get("amount", 0) for item in config.get(key, []))
                for _, key in [
                    ("", "fixed_loans"), ("", "card_minimums"), ("", "utilities"),
                    ("", "insurance"), ("", "childcare"), ("", "subscriptions"),
                    ("", "home_services"),
                ]
            )
            lines.append(f"\n{'─' * 40}")
            lines.append(f"총 지출 예산: ${grand_fixed_total + total_budget:,.0f} / 월 수입: ${income:,.0f}")

        # Card-level spending breakdown
        card_spending = _get_month_spending_by_card(session, today.year, today.month)
        if card_spending:
            lines.append(f"\n💳 카드별 이번 달 신규 결제:")
            for card_key, (total, count) in sorted(
                card_spending.items(), key=lambda x: x[1][0], reverse=True
            ):
                card_display = CARD_NAMES.get(card_key, card_key)
                if card_key in STOP_USING_CARDS:
                    note = " ⚠️ 사용 중단 권장!"
                elif card_key in WEEKLY_PAYOFF_CARDS:
                    note = f" 📌 주간 정산 필요 — 이번 달 신규 ${total:.2f}"
                else:
                    note = ""
                lines.append(f"  • {card_display}: ${total:.2f} ({count}건){note}")

        return "\n".join(lines)
    finally:
        session.close()


def get_debt_progress() -> str:
    """Show debt payoff progress including card balances, new charges, and milestones."""
    init_db()
    config = _load_budget_targets()
    debts = config.get("debts", {})
    cards = debts.get("credit_cards", [])
    milestones = debts.get("milestones", [])

    if not cards:
        return "카드 상환 정보가 없어요. config/budget_targets.yaml을 확인해주세요."

    # Get this month's new charges by card from DB
    session = get_session()
    try:
        today = date.today()
        card_spending = _get_month_spending_by_card(session, today.year, today.month)
    finally:
        session.close()

    # Map YAML card names to our card keys for matching
    yaml_to_key = {
        "Card G": "card_g",
        "Card D (Store Credit)": "card_d",
        "Card C (Cashback)": "card_c",
        "Card E (Points)": "card_e",
        "Card F (Miles)": "card_f",
        "Card B (Travel)": "card_b",
        "Card A (Rewards)": "card_a",
    }
    # Match by last4 digits
    last4_to_key = {
        "1004": "card_d",
        "1005": "card_e",
        "1003": "card_c",
        "1002": "card_b",
        "1001": "card_a",
        "1006": "card_g",
        "1007": "card_f",
    }

    # Get this month's payments (negative amounts or payments category)
    # For weekly payoff cards, also look up month payments made TO the card
    month_payments_by_card = {}
    session2 = get_session()
    try:
        from sqlalchemy import extract
        # Payments are typically logged as card_payments category
        payment_txns = (
            session2.query(Transaction)
            .filter(extract("year", Transaction.date) == today.year)
            .filter(extract("month", Transaction.date) == today.month)
            .filter(Transaction.category == "card_payments")
            .all()
        )
        for txn in payment_txns:
            store_lower = (txn.store or "").lower()
            # Match payment to card by store name keywords
            for card_name, card_key in yaml_to_key.items():
                if any(kw in store_lower for kw in card_name.lower().split()):
                    month_payments_by_card[card_key] = (
                        month_payments_by_card.get(card_key, 0) + txn.amount
                    )
                    break
    finally:
        session2.close()

    def _bal(c):
        return c.get("balance", c.get("total_balance", 0))

    total_cc_debt = sum(_bal(c) for c in cards)
    lines = [f"💳 카드 상환 현황 (총 CC 잔액: ${total_cc_debt:,.2f})\n"]

    for card in cards:
        status = card.get("status", "")
        is_current = "PAYING OFF NOW" in status
        is_minimums = "MINIMUMS" in status
        marker = "👉 " if is_current else "   "

        apr = card.get("interest_rate", 0)
        payoff = card.get("payoff_date", "")

        # Find matching card key for new charges lookup
        last4 = str(card.get("last4", ""))
        card_key = last4_to_key.get(last4) or yaml_to_key.get(card["name"])
        new_charges = 0.0
        if card_key and card_key in card_spending:
            new_charges = card_spending[card_key][0]

        is_weekly_payoff = card_key in WEEKLY_PAYOFF_CARDS

        if is_weekly_payoff:
            # Special display for Card A & Card B: show balance tracking
            base_balance = _bal(card)
            payments_made = month_payments_by_card.get(card_key, 0)
            current_balance = base_balance + new_charges - payments_made

            if new_charges <= payments_made:
                balance_status = "유지 중 ✅" if payments_made > 0 else ""
            else:
                balance_status = "❌ 잔액 증가!"

            lines.append(f"{marker}{card['name']}: (APR {apr}%) — 🔄 주간 정산 카드")
            lines.append(f"      기존 잔액: ${base_balance:,.2f}")
            if new_charges > 0:
                lines.append(f"      {today.strftime('%m')}월 신규 결제: +${new_charges:,.2f}")
            if payments_made > 0:
                lines.append(f"      {today.strftime('%m')}월 결제액: -${payments_made:,.2f}")
            if new_charges > 0 or payments_made > 0:
                lines.append(f"      현재 잔액: ${current_balance:,.2f} {balance_status}")
            lines.append(f"      장기 목표: 카드 1~6 완납 후 잔액 상환 (2027~)")
        else:
            status_label = ""
            if is_current:
                status_label = " ← 지금 갚는 중!"
            elif is_minimums:
                status_label = " (최소 결제)"

            balance_line = (
                f"{marker}{card['name']}: ${_bal(card):,.2f} "
                f"(APR {apr}%)"
                f" — 목표: {payoff}{status_label}"
            )
            if new_charges > 0:
                balance_line += f"\n      🚨 이번 달 신규 결제: ${new_charges:,.2f}"

            lines.append(balance_line)

    # Show loans summary
    loans = debts.get("loans", [])
    if loans:
        lines.append(f"\n📋 대출:")
        for loan in loans:
            lines.append(
                f"   {loan['name']}: ${loan['balance']:,.2f} "
                f"(APR {loan.get('interest_rate', 0)}%, "
                f"월 ${loan.get('minimum_payment', 0):,.0f})"
            )

    if milestones:
        lines.append(f"\n🎯 마일스톤:")
        today_str = date.today().strftime("%Y-%m")
        for ms in milestones:
            ms_date = str(ms["date"])
            check = "✅" if ms_date <= today_str else "⬜"
            celebration = f" {ms.get('celebration_ko', '')}" if ms_date <= today_str else ""
            lines.append(f"  {check} {ms_date}: {ms['event']}{celebration}")

    lines.append(f"\n목표: 2026년 12월까지 6장 완납! 할 수 있어요! 💪")

    return "\n".join(lines)


def get_weekly_card_payments() -> str:
    """Show this week's new charges by card with payment recommendations.

    Groups transactions Mon–today by card, shows how much to pay each card
    to prevent balance growth. Excludes debit/cash (already paid).
    """
    init_db()
    session = get_session()
    try:
        today = date.today()
        monday = today - timedelta(days=today.weekday())

        # Get all transactions this week with card info
        txns = (
            session.query(Transaction)
            .filter(Transaction.date >= monday)
            .filter(Transaction.date <= today)
            .filter(Transaction.card.isnot(None))
            .all()
        )

        if not txns:
            return (
                f"💳 이번 주 ({monday.strftime('%m/%d')} ~ {today.strftime('%m/%d')}) "
                f"카드별 결제 내역\n\n카드 결제 기록이 없어요."
            )

        # Group by card: {card_key: {total, count, stores: [...]}}
        card_data = {}
        for txn in txns:
            key = txn.card
            if key not in card_data:
                card_data[key] = {"total": 0.0, "count": 0, "stores": []}
            card_data[key]["total"] += txn.amount
            card_data[key]["count"] += 1
            if txn.amount == int(txn.amount):
                card_data[key]["stores"].append(f"{txn.store} ${txn.amount:.0f}")
            else:
                card_data[key]["stores"].append(f"{txn.store} ${txn.amount:.2f}")

        lines = [
            f"💳 이번 주 카드별 신규 결제 → 갚아야 할 금액 "
            f"({monday.strftime('%m/%d')} ~ {today.strftime('%m/%d')})\n"
        ]

        total_to_pay = 0.0
        debit_cash_total = 0.0

        # Sort: credit cards first (highest amount), then debit/cash
        for card_key, data in sorted(
            card_data.items(),
            key=lambda x: (x[0] in ("debit", "cash"), -x[1]["total"]),
        ):
            card_display = CARD_NAMES.get(card_key, card_key)
            total = data["total"]
            count = data["count"]
            store_list = ", ".join(data["stores"][:5])  # Show up to 5 stores
            if len(data["stores"]) > 5:
                store_list += f" 외 {len(data['stores']) - 5}건"

            if card_key in ("debit", "cash"):
                debit_cash_total += total
                lines.append(
                    f"  {card_display}: ${total:.2f} ({count}건) — 자동 차감 ✅"
                )
                lines.append(f"    ({store_list})")
            else:
                total_to_pay += total
                note = ""
                if card_key in STOP_USING_CARDS:
                    note = " ⚠️ 사용 중단 권장 카드!"
                elif card_key in WEEKLY_PAYOFF_CARDS:
                    note = " 📌 주간 정산"
                lines.append(
                    f"  {card_display}: ${total:.2f} 결제 → ${total:.2f} 갚기{note}"
                )
                lines.append(f"    ({store_list})")

        lines.append(f"  {'─' * 30}")

        if total_to_pay > 0:
            lines.append(f"\n  💳 이번 주 카드 정산")
            lines.append(f"  ─────────────")
            lines.append(f"  총 결제 추천: ${total_to_pay:.2f}")
            lines.append(f"\n  이렇게 매주 갚으면 잔액이 안 늘어나고 포인트는 계속 적립돼요! ✨")

            # Find current target card from config
            config = _load_budget_targets()
            debts = config.get("debts", {})
            cards = debts.get("credit_cards", [])
            current_target = None
            for c in cards:
                if "PAYING OFF NOW" in c.get("status", ""):
                    current_target = c["name"]
                    break

            if current_target:
                lines.append(
                    f"  추가로 여유 있으면 [{current_target}]에 더 갚으세요! 💪"
                )
        else:
            lines.append(f"  신용카드 사용 $0 — 완벽해요! 🎉")

        # Count transactions without card
        no_card_txns = (
            session.query(func.count(Transaction.id))
            .filter(Transaction.date >= monday)
            .filter(Transaction.date <= today)
            .filter(Transaction.card.is_(None))
            .scalar()
        )
        if no_card_txns and no_card_txns > 0:
            lines.append(
                f"\n  ⚠️ 카드 미지정 거래 {no_card_txns}건 — "
                f"카드 정보를 알려주시면 더 정확한 추적이 가능해요!"
            )

        return "\n".join(lines)
    finally:
        session.close()


def parse_bank_csv(csv_content: str, card: str = None, account_key: str = None) -> dict:
    """Parse Bank CSV format with account-aware logic.

    Args:
        csv_content: raw CSV text
        card: card key to assign (legacy, overridden by account_key)
        account_key: key from ACCOUNTS dict — determines checking vs credit card logic

    Returns dict with:
        transactions: list of {date, amount, store, category, description, card}
        excluded_transfers: int (checking only)
        excluded_payroll: int (checking only)
        excluded_interest: int
        purchases_count: int
        purchases_total: float
        payments_count: int
        payments_total: float
        account_name: str
    """
    import csv
    import io

    # Resolve account info
    account = ACCOUNTS.get(account_key, {}) if account_key else {}
    account_type = account.get("type", "credit_card")
    card_to_use = account.get("card_key") or card
    account_name = account.get("name", card or "Unknown")
    is_checking = account_type == "checking"

    reader = csv.reader(io.StringIO(csv_content))
    header = None
    transactions = []
    excluded_transfers = 0
    excluded_payroll = 0
    excluded_interest = 0
    purchases_count = 0
    purchases_total = 0.0
    payments_count = 0
    payments_total = 0.0

    for row in reader:
        if not row:
            continue
        # Detect header row
        if header is None:
            lower_row = [c.lower().strip() for c in row]
            if any("date" in c for c in lower_row):
                header = lower_row
                continue
            else:
                continue

        if len(row) < len(header):
            continue

        row_dict = {header[i]: row[i].strip() for i in range(len(header))}

        # Get date
        date_str = (
            row_dict.get("transaction date")
            or row_dict.get("posting date")
            or row_dict.get("post date")
            or row_dict.get("date", "")
        )
        if not date_str:
            continue

        # Parse date (Bank uses MM/DD/YYYY)
        try:
            parsed_date = datetime.strptime(date_str, "%m/%d/%Y").date()
        except ValueError:
            try:
                parsed_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            except ValueError:
                continue

        # Get amount
        amount_str = row_dict.get("amount", "0").replace(",", "").replace("$", "")
        try:
            amount = float(amount_str)
        except ValueError:
            continue

        store = row_dict.get("description", "Unknown").strip()
        store_lower = store.lower()
        memo = row_dict.get("memo", "").strip() or None

        # ── CHECKING ACCOUNT LOGIC ──
        if is_checking:
            # Filter inter-account transfers
            if any(kw in store_lower for kw in _TRANSFER_KEYWORDS):
                excluded_transfers += 1
                continue

            # Filter payroll deposits
            if amount > 0 and any(kw in store_lower for kw in _PAYROLL_KEYWORDS):
                excluded_payroll += 1
                continue

            # Filter interest charges
            if "interest" in store_lower:
                excluded_interest += 1
                continue

            # Checking: negative = outgoing (expenses), positive = incoming
            if amount < 0:
                # Outgoing — this is an expense
                purchases_count += 1
                purchases_total += abs(amount)
                category = guess_category(store)
                transactions.append({
                    "date": parsed_date.strftime("%Y-%m-%d"),
                    "amount": abs(amount),
                    "store": store,
                    "category": category,
                    "description": memo,
                    "card": card_to_use,
                })
            else:
                # Positive in checking = income or misc credit — skip for now
                # (not payroll, not transfer — could be refund, rent income, etc.)
                payments_count += 1
                payments_total += amount
                continue

        # ── CREDIT CARD LOGIC ──
        else:
            # Filter interest charges
            if "interest" in store_lower and "charge" in store_lower:
                excluded_interest += 1
                continue

            # Bank CC: negative = charge, positive = payment/credit
            if amount < 0:
                # Negative on CC = charge (purchase)
                purchases_count += 1
                purchases_total += abs(amount)
                category = guess_category(store)
                transactions.append({
                    "date": parsed_date.strftime("%Y-%m-%d"),
                    "amount": abs(amount),
                    "store": store,
                    "category": category,
                    "description": memo,
                    "card": card_to_use,
                })
            else:
                # Positive on CC = payment/credit
                payments_count += 1
                payments_total += amount
                continue

    return {
        "transactions": transactions,
        "excluded_transfers": excluded_transfers,
        "excluded_payroll": excluded_payroll,
        "excluded_interest": excluded_interest,
        "purchases_count": purchases_count,
        "purchases_total": purchases_total,
        "payments_count": payments_count,
        "payments_total": payments_total,
        "account_name": account_name,
    }


def save_imported_transactions(transactions: list) -> str:
    """Save a list of pre-parsed transactions to the database.

    Each item: {date, amount, store, category, card?, description?}
    Returns summary.
    """
    return log_multiple_transactions(transactions)


def _normalize_store(name: str) -> str:
    """Normalize store name for duplicate matching.

    Bank truncates store names differently between exports, so we use
    the first 8 chars after stripping/lowering. This handles variations
    like 'BRGHTWHL M MONTESSORI' vs 'BRGHTWHLL M MONTESSORI'.
    """
    return name.strip().lower()[:8]


def check_duplicates(transactions: list) -> list:
    """Check parsed transactions against database for duplicates.

    Matching: date + amount + normalized store (first 8 chars) + card.
    Returns the same list with an added 'is_duplicate' boolean on each item.
    """
    if not transactions:
        return transactions

    # Parse dates from string to date objects for querying
    from datetime import datetime as dt
    dates = []
    for txn in transactions:
        d = txn["date"]
        if isinstance(d, str):
            d = dt.strptime(d, "%Y-%m-%d").date()
        dates.append(d)

    min_date = min(dates)
    max_date = max(dates)

    # Query existing transactions in the date range
    session = get_session()
    try:
        existing = session.query(Transaction).filter(
            Transaction.date >= min_date,
            Transaction.date <= max_date,
        ).all()

        # Build lookup set: (date, amount, normalized_store, card)
        existing_set = set()
        for t in existing:
            existing_set.add((
                t.date,
                t.amount,
                _normalize_store(t.store),
                t.card or "",
            ))

        # Mark duplicates
        result = []
        for txn, d in zip(transactions, dates):
            txn_copy = dict(txn)
            key = (
                d,
                txn["amount"],
                _normalize_store(txn["store"]),
                txn.get("card", "") or "",
            )
            txn_copy["is_duplicate"] = key in existing_set
            result.append(txn_copy)

        return result
    finally:
        session.close()


# Map statement header keywords to our card keys
STATEMENT_CARD_MAP = {
    "rewards card": "card_a",
    "card a": "card_a",
    "cashback card": "card_c",
    "travel card": "card_b",
    "card b": "card_b",
    "card g": "card_g",
    "store credit": "card_d",
    "card d": "card_d",
    "points card": "card_e",
    "card e": "card_e",
    "miles card": "card_f",
    "card f": "card_f",
}


def parse_statement_images(
    image_paths: list, api_key: str,
    card_override: str = None, account_key: str = None,
) -> dict:
    """Parse statement screenshot(s) using Claude Vision API.

    Args:
        image_paths: list of file paths to statement images
        api_key: Anthropic API key
        card_override: if provided, use this card key (legacy)
        account_key: key from ACCOUNTS dict — determines card + type

    Returns dict with:
        transactions, card_detected, card_detected_name, errors, raw_count,
        excluded_transfers, excluded_payroll, purchases_count/total, payments_count/total
    """
    import anthropic
    import base64
    import json

    # Resolve account info
    account = ACCOUNTS.get(account_key, {}) if account_key else {}
    is_checking = account.get("type") == "checking"
    card_from_account = account.get("card_key")

    client = anthropic.Anthropic(api_key=api_key)

    # Build image content blocks
    image_blocks = []
    for path in image_paths:
        lower_path = path.lower()
        if lower_path.endswith(".png"):
            media_type = "image/png"
        elif lower_path.endswith((".jpg", ".jpeg")):
            media_type = "image/jpeg"
        elif lower_path.endswith(".webp"):
            media_type = "image/webp"
        elif lower_path.endswith(".gif"):
            media_type = "image/gif"
        elif lower_path.endswith(".pdf"):
            media_type = "application/pdf"
        else:
            media_type = "image/png"

        with open(path, "rb") as f:
            image_data = base64.standard_b64encode(f.read()).decode("utf-8")

        if media_type == "application/pdf":
            image_blocks.append({
                "type": "document",
                "source": {"type": "base64", "media_type": media_type, "data": image_data},
            })
        else:
            image_blocks.append({
                "type": "image",
                "source": {"type": "base64", "media_type": media_type, "data": image_data},
            })

    # Build instruction based on account type
    if is_checking:
        instruction = (
            "Extract ALL transactions from this bank checking account statement image(s).\n\n"
            "For each transaction return:\n"
            "- date: in YYYY-MM-DD format\n"
            "- store: merchant/payee name exactly as shown\n"
            "- amount: the dollar amount as a positive number\n"
            "- direction: 'debit' for money going OUT, 'credit' for money coming IN\n\n"
            "ALSO identify the account name/number from the header if visible.\n\n"
            "Include ALL transactions — debits, credits, payments, deposits. I will filter.\n\n"
            "Return ONLY valid JSON in this exact format, no other text:\n"
            '{"account": "account name/number", '
            '"transactions": [{"date": "2026-03-01", "store": "COSTCO", "amount": 142.00, "direction": "debit"}]}\n\n'
            "If the image is too blurry: "
            '{"account": null, "transactions": [], "error": "이미지가 잘 안 보여요"}'
        )
    else:
        instruction = (
            "Extract ALL transactions from this credit card statement image(s).\n\n"
            "For each transaction return:\n"
            "- date: in YYYY-MM-DD format\n"
            "- store: merchant/store name exactly as shown\n"
            "- amount: positive number (dollar amount)\n"
            "- direction: 'purchase' for charges, 'payment' for payments/credits/refunds\n\n"
            "ALSO identify which credit card from the header/logo.\n\n"
            "Include ALL transactions including payments. I will filter.\n\n"
            "Return ONLY valid JSON in this exact format, no other text:\n"
            '{"card": "card name from header", '
            '"transactions": [{"date": "2026-03-01", "store": "COSTCO", "amount": 142.00, "direction": "purchase"}]}\n\n'
            "If the image is too blurry: "
            '{"card": null, "transactions": [], "error": "이미지가 잘 안 보여요"}'
        )

    image_blocks.append({"type": "text", "text": instruction})

    try:
        response = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=8192,
            messages=[{"role": "user", "content": image_blocks}],
        )

        raw_text = ""
        for block in response.content:
            if hasattr(block, "text"):
                raw_text += block.text

        json_text = raw_text.strip()
        if json_text.startswith("```"):
            lines = json_text.split("\n")
            json_text = "\n".join(lines[1:-1]) if lines[-1].strip() == "```" else "\n".join(lines[1:])
            json_text = json_text.strip()

        parsed = json.loads(json_text)

    except json.JSONDecodeError:
        return {
            "transactions": [], "card_detected": None, "card_detected_name": "",
            "errors": ["Claude의 응답을 파싱할 수 없었어요. 다시 시도해주세요."],
            "raw_count": 0, "excluded_transfers": 0, "excluded_payroll": 0,
            "purchases_count": 0, "purchases_total": 0, "payments_count": 0, "payments_total": 0,
            "account_name": account.get("name", ""),
        }
    except Exception as e:
        return {
            "transactions": [], "card_detected": None, "card_detected_name": "",
            "errors": [f"API 오류: {str(e)}"],
            "raw_count": 0, "excluded_transfers": 0, "excluded_payroll": 0,
            "purchases_count": 0, "purchases_total": 0, "payments_count": 0, "payments_total": 0,
            "account_name": account.get("name", ""),
        }

    if parsed.get("error"):
        return {
            "transactions": [], "card_detected": None, "card_detected_name": "",
            "errors": [parsed["error"]],
            "raw_count": 0, "excluded_transfers": 0, "excluded_payroll": 0,
            "purchases_count": 0, "purchases_total": 0, "payments_count": 0, "payments_total": 0,
            "account_name": account.get("name", ""),
        }

    # Detect card from response
    card_name_raw = parsed.get("card", "") or parsed.get("account", "") or ""
    card_detected = None
    if card_name_raw and not is_checking:
        name_lower = card_name_raw.lower()
        for keyword, card_key in STATEMENT_CARD_MAP.items():
            if keyword in name_lower:
                card_detected = card_key
                break

    card_to_use = card_from_account or card_override or card_detected

    raw_transactions = parsed.get("transactions", [])
    raw_count = len(raw_transactions)

    transactions = []
    errors = []
    excluded_transfers = 0
    excluded_payroll = 0
    purchases_count = 0
    purchases_total = 0.0
    payments_count = 0
    payments_total = 0.0

    for i, txn in enumerate(raw_transactions):
        try:
            txn_date = txn.get("date", "")
            store = txn.get("store", "Unknown")
            amount = float(txn.get("amount", 0))
            direction = txn.get("direction", "").lower()
            store_lower = store.lower()

            if amount == 0:
                continue

            try:
                datetime.strptime(txn_date, "%Y-%m-%d")
            except ValueError:
                errors.append(f"❓ 날짜 오류 (#{i+1}): {store} — 건너뜀")
                continue

            if is_checking:
                if any(kw in store_lower for kw in _TRANSFER_KEYWORDS):
                    excluded_transfers += 1
                    continue
                if direction == "credit" and any(kw in store_lower for kw in _PAYROLL_KEYWORDS):
                    excluded_payroll += 1
                    continue
                if "interest" in store_lower:
                    continue
                if direction == "debit":
                    purchases_count += 1
                    purchases_total += abs(amount)
                    category = guess_category(store)
                    transactions.append({
                        "date": txn_date, "amount": abs(amount), "store": store,
                        "category": category, "card": card_to_use, "description": None,
                    })
                else:
                    payments_count += 1
                    payments_total += abs(amount)
            else:
                if "interest" in store_lower and "charge" in store_lower:
                    continue
                if direction in ("purchase", "debit", "charge") or (not direction and amount > 0):
                    purchases_count += 1
                    purchases_total += abs(amount)
                    category = guess_category(store)
                    transactions.append({
                        "date": txn_date, "amount": abs(amount), "store": store,
                        "category": category, "card": card_to_use, "description": None,
                    })
                else:
                    payments_count += 1
                    payments_total += abs(amount)

        except (ValueError, TypeError) as e:
            errors.append(f"❓ 파싱 오류 (#{i+1}): {str(e)}")

    return {
        "transactions": transactions,
        "card_detected": card_detected,
        "card_detected_name": card_name_raw,
        "errors": errors,
        "raw_count": raw_count,
        "excluded_transfers": excluded_transfers,
        "excluded_payroll": excluded_payroll,
        "purchases_count": purchases_count,
        "purchases_total": purchases_total,
        "payments_count": payments_count,
        "payments_total": payments_total,
        "account_name": account.get("name", card_name_raw or "Unknown"),
    }


# ── Budget Planning ──────────────────────────────────────────────────

def generate_budget_plan(months_to_analyze: int = 3) -> str:
    """Analyze real spending data and generate two budget plan options.

    Pulls 1-3 months of actual transaction data, compares to current budget,
    and generates:
      Option A: 현실적 예산 (Realistic) — modest cuts based on actual patterns
      Option B: 절약 예산 (Aggressive) — maximizes debt payoff surplus

    Returns a formatted text report for the agent to present.
    """
    init_db()
    session = get_session()
    try:
        from sqlalchemy import extract
        from collections import defaultdict

        today = date.today()
        config = _load_budget_targets()
        budgets = config.get("monthly_budgets", {})
        income = config.get("income", {}).get("total", 0)

        # Calculate fixed expenses total
        FIXED_GROUPS = [
            "fixed_loans", "card_minimums", "utilities",
            "insurance", "childcare", "subscriptions", "home_services",
        ]
        fixed_total = sum(
            sum(item.get("amount", 0) for item in config.get(key, []))
            for key in FIXED_GROUPS
        )

        # Collect spending data for the last N months
        monthly_data = {}  # {(year, month): {category: total}}
        months_found = 0

        for offset in range(months_to_analyze):
            # Go back offset months from current
            m = today.month - offset
            y = today.year
            while m < 1:
                m += 12
                y -= 1

            spending = _get_month_spending(session, y, m)

            # Only count months that have variable spending data
            var_spending = {k: v for k, v in spending.items() if k in budgets}
            if var_spending:
                monthly_data[(y, m)] = var_spending
                months_found += 1

        if months_found == 0:
            return (
                "📊 예산 분석 결과\n\n"
                "아직 지출 데이터가 없어서 분석할 수 없어요.\n"
                "먼저 지출을 기록하거나 CSV를 가져와주세요!"
            )

        # Calculate averages per category
        cat_averages = {}
        cat_monthly_detail = defaultdict(list)  # {category: [m1_total, m2_total, ...]}

        for cat in budgets:
            totals = []
            for (y, m), spending in monthly_data.items():
                totals.append(spending.get(cat, 0.0))
            cat_averages[cat] = sum(totals) / len(totals) if totals else 0.0
            cat_monthly_detail[cat] = totals

        # Determine consistency: std dev / mean — low = consistent, high = variable
        cat_consistency = {}
        for cat, totals in cat_monthly_detail.items():
            avg = cat_averages[cat]
            if avg > 0 and len(totals) > 1:
                variance = sum((t - avg) ** 2 for t in totals) / len(totals)
                std_dev = variance ** 0.5
                cv = std_dev / avg  # coefficient of variation
                cat_consistency[cat] = cv
            else:
                cat_consistency[cat] = 0.0

        # Build the analysis report
        lines = []
        lines.append(f"📊 실제 지출 패턴 분석 (최근 {months_found}개월 평균)\n")

        # Month labels for detail
        month_labels = []
        for (y, m) in sorted(monthly_data.keys()):
            month_labels.append(f"{m}월")

        lines.append(f"{'카테고리':<14} {'현재 예산':>8} {'실제 평균':>8} {'차이':>10} {'패턴'}")
        lines.append("─" * 55)

        total_current_budget = 0
        total_avg_spending = 0.0
        over_cats = []
        under_cats = []

        for cat, limits in budgets.items():
            target = limits.get("target", 0)
            avg = cat_averages.get(cat, 0.0)
            diff = avg - target
            cat_name = CATEGORY_NAMES.get(cat, cat)
            cv = cat_consistency.get(cat, 0.0)

            if cv > 0.5:
                pattern = "변동큼"
            elif cv > 0.2:
                pattern = "보통"
            else:
                pattern = "일정"

            if diff > 0:
                diff_str = f"+${diff:.0f} 초과!"
                over_cats.append((cat, cat_name, target, avg, diff))
            elif diff < -20:
                diff_str = f"-${abs(diff):.0f} 여유"
                under_cats.append((cat, cat_name, target, avg, diff))
            else:
                diff_str = "적정"

            lines.append(
                f"  {cat_name:<12} ${target:>6,.0f}  ${avg:>7,.0f}  {diff_str:<10} {pattern}"
            )
            total_current_budget += target
            total_avg_spending += avg

        lines.append("─" * 55)
        total_diff = total_avg_spending - total_current_budget
        lines.append(
            f"  {'합계':<12} ${total_current_budget:>6,.0f}  ${total_avg_spending:>7,.0f}  "
            f"{'+'if total_diff > 0 else ''}{total_diff:+,.0f}"
        )

        # Available for variable budget
        available = income - fixed_total
        lines.append(f"\n💰 월 수입: ${income:,.0f}")
        lines.append(f"🏠 고정비: ${fixed_total:,.0f}")
        lines.append(f"💵 변동비 가용 금액: ${available:,.0f}")
        lines.append(f"📈 현재 변동비 예산: ${total_current_budget:,.0f}")
        lines.append(f"💸 실제 평균 지출: ${total_avg_spending:,.0f}")
        surplus = available - total_current_budget
        if surplus > 0:
            lines.append(f"✨ 여유분 (추가 상환 가능): ${surplus:,.0f}/월")

        # Key insights
        lines.append(f"\n🔍 핵심 분석:")
        if over_cats:
            lines.append("  ⚠️ 예산 초과 카테고리:")
            for cat, name, target, avg, diff in over_cats:
                lines.append(f"    • {name}: 예산 ${target:,.0f} vs 실제 ${avg:,.0f} (+${diff:,.0f})")
        if under_cats:
            lines.append("  ✅ 여유 있는 카테고리:")
            for cat, name, target, avg, diff in under_cats:
                lines.append(f"    • {name}: 예산 ${target:,.0f} vs 실제 ${avg:,.0f} (${diff:,.0f})")

        # ── Option A: Realistic budget ──
        lines.append(f"\n{'═' * 55}")
        lines.append("💡 Option A: 현실적 예산 (Realistic)")
        lines.append("실제 지출 패턴 기반, 약간의 절감 적용\n")

        option_a = {}
        total_a = 0
        for cat, limits in budgets.items():
            target = limits.get("target", 0)
            avg = cat_averages.get(cat, 0.0)
            cat_name = CATEGORY_NAMES.get(cat, cat)

            if avg > target:
                # Over budget — set to midpoint between current budget and actual
                new_target = round((target + avg) / 2 / 25) * 25  # round to $25
                # But never exceed actual average
                new_target = min(new_target, round(avg / 25) * 25)
            elif avg < target * 0.7:
                # Significantly under — bring closer to actual + cushion
                new_target = round((avg * 1.2) / 25) * 25
                new_target = max(new_target, 25)  # minimum $25
            else:
                # Close to budget — keep
                new_target = target

            option_a[cat] = new_target
            total_a += new_target

            change = new_target - target
            if change != 0:
                arrow = "↑" if change > 0 else "↓"
                lines.append(
                    f"  {cat_name:<12} ${target:>6,.0f} → ${new_target:>6,.0f} ({arrow}${abs(change):,.0f})"
                )
            else:
                lines.append(f"  {cat_name:<12} ${target:>6,.0f} → ${new_target:>6,.0f} (유지)")

        surplus_a = available - total_a
        lines.append(f"  {'─' * 40}")
        lines.append(f"  합계: ${total_a:,.0f} (여유분: ${surplus_a:,.0f})")
        lines.append(f"  난이도: ⭐⭐ 달성 가능")

        # ── Option B: Aggressive budget ──
        lines.append(f"\n{'═' * 55}")
        lines.append("🔥 Option B: 절약 예산 (Aggressive)")
        lines.append("최대 절감, 카드 빚 빨리 갚기 우선\n")

        option_b = {}
        total_b = 0
        for cat, limits in budgets.items():
            target = limits.get("target", 0)
            avg = cat_averages.get(cat, 0.0)
            cat_name = CATEGORY_NAMES.get(cat, cat)

            if cat in ("groceries",):
                # Essential — modest cut only
                new_target = round(min(avg * 0.95, target) / 25) * 25
                new_target = max(new_target, 400)  # minimum for family of 4
            elif cat in ("gas",):
                # Hard to cut — keep near actual
                new_target = round(avg / 25) * 25
                new_target = max(new_target, 100)
            elif cat in ("work_meals",):
                # Can pack lunch more
                new_target = round(avg * 0.6 / 25) * 25
                new_target = max(new_target, 50)
            elif cat in ("dining_out",):
                # Biggest savings opportunity
                new_target = 100  # hard cap
            elif cat in ("shopping_amazon",):
                new_target = 50  # strict
            elif cat in ("personal",):
                new_target = 75  # strict
            elif cat in ("misc",):
                new_target = 50
            else:
                new_target = round(min(avg * 0.8, target) / 25) * 25
                new_target = max(new_target, 25)

            option_b[cat] = new_target
            total_b += new_target

            change = new_target - target
            if change != 0:
                arrow = "↑" if change > 0 else "↓"
                lines.append(
                    f"  {cat_name:<12} ${target:>6,.0f} → ${new_target:>6,.0f} ({arrow}${abs(change):,.0f})"
                )
            else:
                lines.append(f"  {cat_name:<12} ${target:>6,.0f} → ${new_target:>6,.0f} (유지)")

        surplus_b = available - total_b
        lines.append(f"  {'─' * 40}")
        lines.append(f"  합계: ${total_b:,.0f} (여유분: ${surplus_b:,.0f})")
        extra_debt = surplus_b - surplus_a
        if extra_debt > 0:
            lines.append(f"  💪 A안 대비 추가 상환 가능: ${extra_debt:,.0f}/월")
        lines.append(f"  난이도: ⭐⭐⭐⭐ 도전적!")

        # Final prompt
        lines.append(f"\n{'═' * 55}")
        lines.append("이 예산으로 적용할까요?")
        lines.append("  A — 현실적 예산 적용")
        lines.append("  B — 절약 예산 적용")
        lines.append("  수정 — 카테고리별 금액 직접 지정")

        # Store options in the return so the agent can reference them
        lines.append(f"\n[PLAN_DATA_A]{_json_dumps(option_a)}[/PLAN_DATA_A]")
        lines.append(f"[PLAN_DATA_B]{_json_dumps(option_b)}[/PLAN_DATA_B]")

        return "\n".join(lines)
    finally:
        session.close()


def _json_dumps(obj):
    import json
    return json.dumps(obj)


def apply_budget_plan(plan: dict) -> str:
    """Apply a new budget plan to config/budget_targets.yaml.

    Args:
        plan: dict of {category: new_target_amount}

    Updates the monthly_budgets section and recalculates weekly_overrides.
    Returns confirmation message.
    """
    config = _load_budget_targets()
    budgets = config.get("monthly_budgets", {})

    changes = []
    for cat, new_target in plan.items():
        if cat in budgets:
            old = budgets[cat].get("target", 0)
            if old != new_target:
                changes.append((cat, old, new_target))
            budgets[cat]["target"] = new_target

    if not changes:
        return "변경 사항이 없어요. 현재 예산이 이미 동일합니다."

    # Update weekly overrides (target / 4.33)
    weekly = config.get("weekly_overrides", {})
    for cat in plan:
        if cat in budgets:
            weekly[cat] = round(budgets[cat]["target"] / 4.33)
    config["weekly_overrides"] = weekly

    # Write back to YAML
    path = os.path.join(CONFIG_DIR, "budget_targets.yaml")
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(config, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

    # Build confirmation
    lines = ["✅ 새 예산안이 적용되었어요!\n"]
    lines.append(f"{'카테고리':<14} {'이전':>8} {'변경':>8} {'차이':>8}")
    lines.append("─" * 42)
    total_old = 0
    total_new = 0
    for cat, old, new in changes:
        cat_name = CATEGORY_NAMES.get(cat, cat)
        diff = new - old
        arrow = "↑" if diff > 0 else "↓"
        lines.append(f"  {cat_name:<12} ${old:>6,.0f} → ${new:>6,.0f} ({arrow}${abs(diff):,.0f})")
        total_old += old
        total_new += new
    lines.append("─" * 42)
    lines.append(f"  합계 변동: ${total_old:,.0f} → ${total_new:,.0f}")

    # Calculate surplus change
    income = config.get("income", {}).get("total", 0)
    FIXED_GROUPS = [
        "fixed_loans", "card_minimums", "utilities",
        "insurance", "childcare", "subscriptions", "home_services",
    ]
    fixed_total = sum(
        sum(item.get("amount", 0) for item in config.get(key, []))
        for key in FIXED_GROUPS
    )
    total_variable = sum(b.get("target", 0) for b in budgets.values())
    surplus = income - fixed_total - total_variable
    lines.append(f"\n💰 새 변동비 합계: ${total_variable:,.0f}")
    lines.append(f"✨ 여유분 (추가 상환): ${surplus:,.0f}/월")

    lines.append("\n주간 예산도 자동 업데이트되었어요.")
    lines.append("📥 '새 예산안 다운로드 (Excel)'로 내보낼 수 있어요.")

    return "\n".join(lines)


# ── Excel Export Functions ────────────────────────────────────────────

def _auto_fit_columns(ws, min_width=8, max_width=40):
    """Auto-fit column widths based on content."""
    from openpyxl.utils import get_column_letter
    for col in ws.columns:
        max_len = min_width
        # Skip merged cells that lack column_letter
        first_cell = col[0]
        if hasattr(first_cell, "column_letter"):
            col_letter = first_cell.column_letter
        elif hasattr(first_cell, "column"):
            col_letter = get_column_letter(first_cell.column)
        else:
            continue
        for cell in col:
            if cell.value and not isinstance(cell, type(None)):
                try:
                    cell_len = len(str(cell.value))
                    if cell_len > max_len:
                        max_len = cell_len
                except Exception:
                    pass
        ws.column_dimensions[col_letter].width = min(max_len + 2, max_width)


def export_monthly_transactions(year: int = None, month: int = None) -> str:
    """Export this month's transactions + category summary to Excel.

    Returns the file path to the generated .xlsx file.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, numbers, Border, Side
    import re as _re

    today = date.today()
    if year is None:
        year = today.year
    if month is None:
        month = today.month

    config = _load_budget_targets()
    budgets = config.get("monthly_budgets", {})

    session = get_session()
    try:
        from sqlalchemy import extract, desc

        txns = (
            session.query(Transaction)
            .filter(extract("year", Transaction.date) == year)
            .filter(extract("month", Transaction.date) == month)
            .order_by(Transaction.date, Transaction.id)
            .all()
        )

        wb = Workbook()

        # ── Styles ──
        header_font = Font(bold=True, color="FFFFFF", size=11)
        header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
        currency_fmt = '#,##0.00_);[Red](#,##0.00)'
        pct_fmt = '0%'
        thin_border = Border(
            bottom=Side(style="thin", color="D9D9D9"),
        )
        green_fill = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
        yellow_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
        red_fill = PatternFill(start_color="FCE4EC", end_color="FCE4EC", fill_type="solid")
        red_font = Font(color="C62828", bold=True)
        green_font = Font(color="2E7D32")
        total_fill = PatternFill(start_color="D6DCE4", end_color="D6DCE4", fill_type="solid")
        total_font = Font(bold=True, size=11)

        # ═══════════════════════════════════════════
        # Sheet 1: 거래 내역 (Transactions)
        # ═══════════════════════════════════════════
        ws1 = wb.active
        ws1.title = "거래 내역"

        # Title row
        ws1.merge_cells("A1:F1")
        ws1["A1"] = f"{year}년 {month:02d}월 지출 내역"
        ws1["A1"].font = Font(bold=True, size=14)
        ws1["A1"].alignment = Alignment(horizontal="center")

        # Headers
        headers1 = ["날짜", "가맹점", "금액", "카테고리", "카드", "메모"]
        for col_idx, h in enumerate(headers1, 1):
            cell = ws1.cell(row=3, column=col_idx, value=h)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")

        # Data rows
        for row_idx, txn in enumerate(txns, 4):
            ws1.cell(row=row_idx, column=1, value=txn.date).number_format = "YYYY-MM-DD"
            ws1.cell(row=row_idx, column=2, value=txn.store)
            amt_cell = ws1.cell(row=row_idx, column=3, value=txn.amount)
            amt_cell.number_format = currency_fmt
            amt_cell.alignment = Alignment(horizontal="right")
            ws1.cell(row=row_idx, column=4, value=CATEGORY_NAMES.get(txn.category, txn.category))
            ws1.cell(row=row_idx, column=5, value=CARD_NAMES.get(txn.card, txn.card or "—"))
            ws1.cell(row=row_idx, column=6, value=txn.description or "")

            # Alternate row shading
            if row_idx % 2 == 0:
                for c in range(1, 7):
                    ws1.cell(row=row_idx, column=c).fill = PatternFill(
                        start_color="F2F2F2", end_color="F2F2F2", fill_type="solid"
                    )
            for c in range(1, 7):
                ws1.cell(row=row_idx, column=c).border = thin_border

        # Total row
        total_row = len(txns) + 4
        if txns:
            ws1.cell(row=total_row, column=1, value="합계")
            ws1.cell(row=total_row, column=1).font = total_font
            ws1.cell(row=total_row, column=1).fill = total_fill
            total_cell = ws1.cell(
                row=total_row, column=3,
                value=sum(t.amount for t in txns)
            )
            total_cell.number_format = currency_fmt
            total_cell.font = total_font
            total_cell.fill = total_fill
            total_cell.alignment = Alignment(horizontal="right")
            ws1.cell(row=total_row, column=2).fill = total_fill
            ws1.cell(row=total_row, column=4, value=f"{len(txns)}건").fill = total_fill
            ws1.cell(row=total_row, column=5).fill = total_fill
            ws1.cell(row=total_row, column=6).fill = total_fill

        _auto_fit_columns(ws1)

        # ═══════════════════════════════════════════
        # Sheet 2: 카테고리 요약 (Category Summary)
        # ═══════════════════════════════════════════
        ws2 = wb.create_sheet("카테고리 요약")

        ws2.merge_cells("A1:F1")
        ws2["A1"] = f"{year}년 {month:02d}월 카테고리별 요약"
        ws2["A1"].font = Font(bold=True, size=14)
        ws2["A1"].alignment = Alignment(horizontal="center")

        headers2 = ["카테고리", "예산", "사용", "남은", "사용률", "상태"]
        for col_idx, h in enumerate(headers2, 1):
            cell = ws2.cell(row=3, column=col_idx, value=h)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")

        # Compute category totals
        cat_totals = {}
        for txn in txns:
            cat_totals[txn.category] = cat_totals.get(txn.category, 0) + txn.amount

        row_idx = 4
        total_budget_sum = 0
        total_spent_sum = 0.0

        for cat, limits in budgets.items():
            monthly = limits.get("target", 0)
            spent = cat_totals.get(cat, 0.0)
            remaining = monthly - spent
            pct = (spent / monthly) if monthly > 0 else (1.0 if spent > 0 else 0.0)
            cat_name = CATEGORY_NAMES.get(cat, cat)

            ws2.cell(row=row_idx, column=1, value=cat_name)

            budget_cell = ws2.cell(row=row_idx, column=2, value=monthly)
            budget_cell.number_format = currency_fmt
            budget_cell.alignment = Alignment(horizontal="right")

            spent_cell = ws2.cell(row=row_idx, column=3, value=spent)
            spent_cell.number_format = currency_fmt
            spent_cell.alignment = Alignment(horizontal="right")

            rem_cell = ws2.cell(row=row_idx, column=4, value=remaining)
            rem_cell.number_format = currency_fmt
            rem_cell.alignment = Alignment(horizontal="right")

            pct_cell = ws2.cell(row=row_idx, column=5, value=pct)
            pct_cell.number_format = pct_fmt
            pct_cell.alignment = Alignment(horizontal="right")

            # Status + color coding
            if monthly == 0 and spent > 0:
                status = "예산 초과"
                row_fill = red_fill
                spent_cell.font = red_font
            elif pct >= 1.0:
                status = "예산 초과"
                row_fill = red_fill
                spent_cell.font = red_font
            elif pct >= 0.8:
                status = "주의"
                row_fill = yellow_fill
            else:
                status = "양호"
                row_fill = green_fill
                spent_cell.font = green_font

            ws2.cell(row=row_idx, column=6, value=status)

            for c in range(1, 7):
                ws2.cell(row=row_idx, column=c).fill = row_fill
                ws2.cell(row=row_idx, column=c).border = thin_border

            total_budget_sum += monthly
            total_spent_sum += spent
            row_idx += 1

        # Total row
        ws2.cell(row=row_idx, column=1, value="합계").font = total_font
        ws2.cell(row=row_idx, column=1).fill = total_fill
        b = ws2.cell(row=row_idx, column=2, value=total_budget_sum)
        b.number_format = currency_fmt
        b.font = total_font
        b.fill = total_fill
        b.alignment = Alignment(horizontal="right")
        s = ws2.cell(row=row_idx, column=3, value=total_spent_sum)
        s.number_format = currency_fmt
        s.font = total_font
        s.fill = total_fill
        s.alignment = Alignment(horizontal="right")
        r = ws2.cell(row=row_idx, column=4, value=total_budget_sum - total_spent_sum)
        r.number_format = currency_fmt
        r.font = total_font
        r.fill = total_fill
        r.alignment = Alignment(horizontal="right")
        p = ws2.cell(
            row=row_idx, column=5,
            value=(total_spent_sum / total_budget_sum) if total_budget_sum > 0 else 0,
        )
        p.number_format = pct_fmt
        p.font = total_font
        p.fill = total_fill
        p.alignment = Alignment(horizontal="right")
        ws2.cell(row=row_idx, column=6).fill = total_fill

        _auto_fit_columns(ws2)

        # Save
        output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "reports")
        os.makedirs(output_dir, exist_ok=True)
        filename = f"지출내역_{year}_{month:02d}.xlsx"
        filepath = os.path.join(output_dir, filename)
        wb.save(filepath)
        return filepath

    finally:
        session.close()


def export_budget_overview(year: int = None, month: int = None) -> str:
    """Export full budget overview to Excel (4 sheets).

    Sheet 1: 변동비 예산 — Variable budgets vs actual
    Sheet 2: 고정비 — Fixed expenses with payment status
    Sheet 3: 카드 부채 — Card debt tracker
    Sheet 4: 거래 내역 — All transactions

    Returns the file path to the generated .xlsx file.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    import re as _re

    today = date.today()
    if year is None:
        year = today.year
    if month is None:
        month = today.month

    config = _load_budget_targets()
    budgets = config.get("monthly_budgets", {})

    session = get_session()
    try:
        from sqlalchemy import extract

        spending = _get_month_spending(session, year, month)
        fixed_payments = _match_fixed_payments(session, year, month)

        txns = (
            session.query(Transaction)
            .filter(extract("year", Transaction.date) == year)
            .filter(extract("month", Transaction.date) == month)
            .order_by(Transaction.date, Transaction.id)
            .all()
        )

        wb = Workbook()

        # ── Styles ──
        header_font = Font(bold=True, color="FFFFFF", size=11)
        header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
        dark_header_fill = PatternFill(start_color="2F5496", end_color="2F5496", fill_type="solid")
        currency_fmt = '#,##0.00_);[Red](#,##0.00)'
        pct_fmt = '0%'
        thin_border = Border(bottom=Side(style="thin", color="D9D9D9"))
        green_fill = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
        yellow_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
        red_fill = PatternFill(start_color="FCE4EC", end_color="FCE4EC", fill_type="solid")
        red_font = Font(color="C62828", bold=True)
        green_font = Font(color="2E7D32")
        total_fill = PatternFill(start_color="D6DCE4", end_color="D6DCE4", fill_type="solid")
        total_font = Font(bold=True, size=11)
        section_fill = PatternFill(start_color="E8EAF6", end_color="E8EAF6", fill_type="solid")
        section_font = Font(bold=True, size=12, color="1A237E")
        done_fill = PatternFill(start_color="E8F5E9", end_color="E8F5E9", fill_type="solid")
        pending_fill = PatternFill(start_color="FFF3E0", end_color="FFF3E0", fill_type="solid")
        unpaid_fill = PatternFill(start_color="FFEBEE", end_color="FFEBEE", fill_type="solid")

        # ═══════════════════════════════════════════
        # Sheet 1: 변동비 예산 (Variable Budgets)
        # ═══════════════════════════════════════════
        ws1 = wb.active
        ws1.title = "변동비 예산"

        ws1.merge_cells("A1:G1")
        ws1["A1"] = f"{year}년 {month:02d}월 변동비 예산 현황"
        ws1["A1"].font = Font(bold=True, size=14)
        ws1["A1"].alignment = Alignment(horizontal="center")

        headers_v = ["카테고리", "월 예산", "사용", "남은", "사용률", "주간 예산", "상태"]
        for col_idx, h in enumerate(headers_v, 1):
            cell = ws1.cell(row=3, column=col_idx, value=h)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")

        weekly_overrides = config.get("weekly_overrides", {})
        row_idx = 4
        total_budget_sum = 0
        total_spent_sum = 0.0

        for cat, limits in budgets.items():
            monthly = limits.get("target", 0)
            spent = spending.get(cat, 0.0)
            remaining = monthly - spent
            pct = (spent / monthly) if monthly > 0 else (1.0 if spent > 0 else 0.0)
            weekly = weekly_overrides.get(cat, 0)
            cat_name = CATEGORY_NAMES.get(cat, cat)

            ws1.cell(row=row_idx, column=1, value=cat_name)

            for ci, val in [(2, monthly), (3, spent), (4, remaining)]:
                c = ws1.cell(row=row_idx, column=ci, value=val)
                c.number_format = currency_fmt
                c.alignment = Alignment(horizontal="right")

            pct_cell = ws1.cell(row=row_idx, column=5, value=pct)
            pct_cell.number_format = pct_fmt
            pct_cell.alignment = Alignment(horizontal="right")

            wk_cell = ws1.cell(row=row_idx, column=6, value=weekly if weekly else "")
            if weekly:
                wk_cell.number_format = currency_fmt
                wk_cell.alignment = Alignment(horizontal="right")

            # Status + color
            if monthly == 0 and spent > 0:
                status = "예산 초과"
                row_fill = red_fill
                ws1.cell(row=row_idx, column=3).font = red_font
            elif pct >= 1.0:
                status = "예산 초과"
                row_fill = red_fill
                ws1.cell(row=row_idx, column=3).font = red_font
            elif pct >= 0.8:
                status = "주의"
                row_fill = yellow_fill
            else:
                status = "양호"
                row_fill = green_fill
                ws1.cell(row=row_idx, column=3).font = green_font

            ws1.cell(row=row_idx, column=7, value=status)

            for c in range(1, 8):
                ws1.cell(row=row_idx, column=c).fill = row_fill
                ws1.cell(row=row_idx, column=c).border = thin_border

            total_budget_sum += monthly
            total_spent_sum += spent
            row_idx += 1

        # Total row
        ws1.cell(row=row_idx, column=1, value="합계").font = total_font
        for ci, val in [
            (2, total_budget_sum),
            (3, total_spent_sum),
            (4, total_budget_sum - total_spent_sum),
        ]:
            c = ws1.cell(row=row_idx, column=ci, value=val)
            c.number_format = currency_fmt
            c.font = total_font
            c.alignment = Alignment(horizontal="right")
        tp = ws1.cell(
            row=row_idx, column=5,
            value=(total_spent_sum / total_budget_sum) if total_budget_sum > 0 else 0,
        )
        tp.number_format = pct_fmt
        tp.font = total_font
        tp.alignment = Alignment(horizontal="right")
        for c in range(1, 8):
            ws1.cell(row=row_idx, column=c).fill = total_fill

        # Income summary at bottom
        row_idx += 2
        income = config.get("income", {})
        ws1.cell(row=row_idx, column=1, value="월 수입").font = Font(bold=True)
        ic = ws1.cell(row=row_idx, column=2, value=income.get("total", 0))
        ic.number_format = currency_fmt
        ic.alignment = Alignment(horizontal="right")

        FIXED_GROUPS = [
            "fixed_loans", "card_minimums", "utilities",
            "insurance", "childcare", "subscriptions", "home_services",
        ]
        fixed_total = sum(
            sum(item.get("amount", 0) for item in config.get(key, []))
            for key in FIXED_GROUPS
        )
        row_idx += 1
        ws1.cell(row=row_idx, column=1, value="고정비 합계").font = Font(bold=True)
        fc = ws1.cell(row=row_idx, column=2, value=fixed_total)
        fc.number_format = currency_fmt
        fc.alignment = Alignment(horizontal="right")
        row_idx += 1
        ws1.cell(row=row_idx, column=1, value="변동비 예산").font = Font(bold=True)
        vc = ws1.cell(row=row_idx, column=2, value=total_budget_sum)
        vc.number_format = currency_fmt
        vc.alignment = Alignment(horizontal="right")
        row_idx += 1
        ws1.cell(row=row_idx, column=1, value="여유분 (수입-지출)").font = Font(bold=True, color="2E7D32")
        sc = ws1.cell(row=row_idx, column=2, value=income.get("total", 0) - fixed_total - total_budget_sum)
        sc.number_format = currency_fmt
        sc.font = Font(bold=True, color="2E7D32")
        sc.alignment = Alignment(horizontal="right")

        _auto_fit_columns(ws1)

        # ═══════════════════════════════════════════
        # Sheet 2: 고정비 (Fixed Expenses)
        # ═══════════════════════════════════════════
        ws2 = wb.create_sheet("고정비")

        ws2.merge_cells("A1:E1")
        ws2["A1"] = f"{year}년 {month:02d}월 고정비 현황"
        ws2["A1"].font = Font(bold=True, size=14)
        ws2["A1"].alignment = Alignment(horizontal="center")

        FIXED_GROUP_NAMES = {
            "fixed_loans": "필수 고정비 (모기지/대출)",
            "card_minimums": "카드 최소 결제",
            "utilities": "공과금",
            "insurance": "보험",
            "childcare": "육아",
            "subscriptions": "구독 서비스",
            "home_services": "홈서비스",
        }

        row_idx = 3
        grand_budget = 0
        grand_paid = 0.0
        total_items = 0
        paid_items = 0

        for group_key in FIXED_GROUPS:
            items = config.get(group_key, [])
            if not items:
                continue

            group_name = FIXED_GROUP_NAMES.get(group_key, group_key)

            # Section header
            ws2.merge_cells(f"A{row_idx}:E{row_idx}")
            ws2.cell(row=row_idx, column=1, value=group_name).font = section_font
            for c in range(1, 6):
                ws2.cell(row=row_idx, column=c).fill = section_fill
            row_idx += 1

            # Column headers
            for col_idx, h in enumerate(["항목", "예산", "결제 금액", "자동이체", "상태"], 1):
                cell = ws2.cell(row=row_idx, column=col_idx, value=h)
                cell.font = Font(bold=True, size=10, color="333333")
                cell.alignment = Alignment(horizontal="center")
            row_idx += 1

            group_budget = 0
            group_paid = 0.0

            for idx, item in enumerate(items):
                name = item.get("name", "")
                budget_amt = item.get("amount", 0)
                is_autopay = item.get("autopay", False)
                payment = fixed_payments.get((group_key, idx), {})
                paid = payment.get("amount_paid", 0.0)
                matched = payment.get("matched", False)

                ws2.cell(row=row_idx, column=1, value=name)

                bc = ws2.cell(row=row_idx, column=2, value=budget_amt)
                bc.number_format = currency_fmt
                bc.alignment = Alignment(horizontal="right")

                pc = ws2.cell(row=row_idx, column=3, value=paid)
                pc.number_format = currency_fmt
                pc.alignment = Alignment(horizontal="right")

                ws2.cell(row=row_idx, column=4, value="O" if is_autopay else "")
                ws2.cell(row=row_idx, column=4).alignment = Alignment(horizontal="center")

                if matched:
                    status_text = "결제 완료"
                    row_fill_fixed = done_fill
                    paid_items += 1
                elif is_autopay:
                    status_text = "자동이체 (대기)"
                    row_fill_fixed = pending_fill
                else:
                    status_text = "미결제"
                    row_fill_fixed = unpaid_fill

                ws2.cell(row=row_idx, column=5, value=status_text)

                for c in range(1, 6):
                    ws2.cell(row=row_idx, column=c).fill = row_fill_fixed
                    ws2.cell(row=row_idx, column=c).border = thin_border

                group_budget += budget_amt
                group_paid += paid
                total_items += 1
                row_idx += 1

            # Group subtotal
            ws2.cell(row=row_idx, column=1, value="소계").font = Font(bold=True, color="666666")
            sb = ws2.cell(row=row_idx, column=2, value=group_budget)
            sb.number_format = currency_fmt
            sb.font = Font(bold=True, color="666666")
            sb.alignment = Alignment(horizontal="right")
            sp = ws2.cell(row=row_idx, column=3, value=group_paid)
            sp.number_format = currency_fmt
            sp.font = Font(bold=True, color="666666")
            sp.alignment = Alignment(horizontal="right")
            for c in range(1, 6):
                ws2.cell(row=row_idx, column=c).fill = total_fill
            row_idx += 1

            grand_budget += group_budget
            grand_paid += group_paid
            row_idx += 1  # blank row between groups

        # Grand total
        ws2.cell(row=row_idx, column=1, value="고정비 합계").font = Font(bold=True, size=12)
        gb = ws2.cell(row=row_idx, column=2, value=grand_budget)
        gb.number_format = currency_fmt
        gb.font = Font(bold=True, size=12)
        gb.alignment = Alignment(horizontal="right")
        gp = ws2.cell(row=row_idx, column=3, value=grand_paid)
        gp.number_format = currency_fmt
        gp.font = Font(bold=True, size=12)
        gp.alignment = Alignment(horizontal="right")
        ws2.cell(
            row=row_idx, column=5,
            value=f"{paid_items}/{total_items} 결제 완료",
        ).font = Font(bold=True)
        for c in range(1, 6):
            ws2.cell(row=row_idx, column=c).fill = PatternFill(
                start_color="BDD7EE", end_color="BDD7EE", fill_type="solid"
            )

        _auto_fit_columns(ws2)

        # ═══════════════════════════════════════════
        # Sheet 3: 카드 부채 (Card Debt)
        # ═══════════════════════════════════════════
        ws3 = wb.create_sheet("카드 부채")

        ws3.merge_cells("A1:F1")
        ws3["A1"] = f"카드 부채 현황 ({year}년 {month:02d}월)"
        ws3["A1"].font = Font(bold=True, size=14)
        ws3["A1"].alignment = Alignment(horizontal="center")

        debts = config.get("debts", {})
        cards = debts.get("credit_cards", [])
        loans = debts.get("loans", [])
        milestones = debts.get("milestones", [])

        def _bal(c):
            return c.get("balance", c.get("total_balance", 0))

        # Credit Cards section
        ws3.cell(row=3, column=1, value="신용카드").font = section_font
        for c_i in range(1, 7):
            ws3.cell(row=3, column=c_i).fill = section_fill

        headers_d = ["카드", "잔액", "APR", "최소 결제", "상태", "비고"]
        for col_idx, h in enumerate(headers_d, 1):
            cell = ws3.cell(row=4, column=col_idx, value=h)
            cell.font = Font(bold=True, size=10)
            cell.alignment = Alignment(horizontal="center")

        row_idx = 5
        total_cc = 0
        for card in cards:
            balance = _bal(card)
            total_cc += balance
            apr = card.get("interest_rate", 0)
            min_pay = card.get("minimum_payment", 0)
            status = card.get("status", "")
            notes = card.get("notes", "")

            ws3.cell(row=row_idx, column=1, value=card["name"])
            bc = ws3.cell(row=row_idx, column=2, value=balance)
            bc.number_format = currency_fmt
            bc.alignment = Alignment(horizontal="right")
            ws3.cell(row=row_idx, column=3, value=f"{apr}%").alignment = Alignment(horizontal="right")
            mc = ws3.cell(row=row_idx, column=4, value=min_pay)
            mc.number_format = currency_fmt
            mc.alignment = Alignment(horizontal="right")
            ws3.cell(row=row_idx, column=5, value=status)
            ws3.cell(row=row_idx, column=6, value=notes)

            if balance == 0:
                fill = done_fill
            elif "ACTIVE" in status:
                fill = yellow_fill
            else:
                fill = PatternFill(start_color="F5F5F5", end_color="F5F5F5", fill_type="solid")

            for c in range(1, 7):
                ws3.cell(row=row_idx, column=c).fill = fill
                ws3.cell(row=row_idx, column=c).border = thin_border

            row_idx += 1

        # CC total
        ws3.cell(row=row_idx, column=1, value="카드 잔액 합계").font = total_font
        tc = ws3.cell(row=row_idx, column=2, value=total_cc)
        tc.number_format = currency_fmt
        tc.font = total_font
        tc.alignment = Alignment(horizontal="right")
        for c in range(1, 7):
            ws3.cell(row=row_idx, column=c).fill = total_fill
        row_idx += 2

        # Loans section
        if loans:
            ws3.cell(row=row_idx, column=1, value="대출").font = section_font
            for c_i in range(1, 7):
                ws3.cell(row=row_idx, column=c_i).fill = section_fill
            row_idx += 1

            for col_idx, h in enumerate(["대출명", "잔액", "APR", "월 상환", "상환 완료일", "비고"], 1):
                ws3.cell(row=row_idx, column=col_idx).value = h
                ws3.cell(row=row_idx, column=col_idx).font = Font(bold=True, size=10)
                ws3.cell(row=row_idx, column=col_idx).alignment = Alignment(horizontal="center")
            row_idx += 1

            total_loans = 0
            for loan in loans:
                ws3.cell(row=row_idx, column=1, value=loan["name"])
                lb = ws3.cell(row=row_idx, column=2, value=loan.get("balance", 0))
                lb.number_format = currency_fmt
                lb.alignment = Alignment(horizontal="right")
                ws3.cell(row=row_idx, column=3, value=f"{loan.get('interest_rate', 0)}%").alignment = Alignment(horizontal="right")
                lp = ws3.cell(row=row_idx, column=4, value=loan.get("minimum_payment", 0))
                lp.number_format = currency_fmt
                lp.alignment = Alignment(horizontal="right")
                ws3.cell(row=row_idx, column=5, value=loan.get("payoff_date", loan.get("start_date", "")))
                ws3.cell(row=row_idx, column=6, value=loan.get("notes", ""))
                for c in range(1, 7):
                    ws3.cell(row=row_idx, column=c).border = thin_border
                total_loans += loan.get("balance", 0)
                row_idx += 1

            ws3.cell(row=row_idx, column=1, value="대출 합계").font = total_font
            tl = ws3.cell(row=row_idx, column=2, value=total_loans)
            tl.number_format = currency_fmt
            tl.font = total_font
            tl.alignment = Alignment(horizontal="right")
            for c in range(1, 7):
                ws3.cell(row=row_idx, column=c).fill = total_fill
            row_idx += 2

        # Grand total debt
        ws3.cell(row=row_idx, column=1, value="총 부채").font = Font(bold=True, size=13, color="C62828")
        td = ws3.cell(row=row_idx, column=2, value=total_cc + sum(l.get("balance", 0) for l in loans))
        td.number_format = currency_fmt
        td.font = Font(bold=True, size=13, color="C62828")
        td.alignment = Alignment(horizontal="right")
        row_idx += 2

        # Milestones
        if milestones:
            ws3.cell(row=row_idx, column=1, value="마일스톤").font = section_font
            for c_i in range(1, 7):
                ws3.cell(row=row_idx, column=c_i).fill = section_fill
            row_idx += 1

            today_str = today.strftime("%Y-%m-%d")
            for ms in milestones:
                ms_date = str(ms["date"])
                if len(ms_date) == 7:
                    ms_cmp = ms_date + "-31"
                else:
                    ms_cmp = ms_date
                is_done = ms.get("status", "").startswith("\u2705") or ms_cmp <= today_str
                check = "\u2705" if is_done else "\u2B1C"

                ws3.cell(row=row_idx, column=1, value=f"{check} {ms_date}")
                ws3.merge_cells(f"B{row_idx}:F{row_idx}")
                ws3.cell(row=row_idx, column=2, value=ms["event"])
                ms_fill = done_fill if is_done else PatternFill(start_color="FAFAFA", end_color="FAFAFA", fill_type="solid")
                for c in range(1, 7):
                    ws3.cell(row=row_idx, column=c).fill = ms_fill
                    ws3.cell(row=row_idx, column=c).border = thin_border
                row_idx += 1

        _auto_fit_columns(ws3)

        # ═══════════════════════════════════════════
        # Sheet 4: 거래 내역 (All Transactions)
        # ═══════════════════════════════════════════
        ws4 = wb.create_sheet("거래 내역")

        ws4.merge_cells("A1:F1")
        ws4["A1"] = f"{year}년 {month:02d}월 전체 거래 내역"
        ws4["A1"].font = Font(bold=True, size=14)
        ws4["A1"].alignment = Alignment(horizontal="center")

        headers4 = ["날짜", "가맹점", "금액", "카테고리", "카드", "메모"]
        for col_idx, h in enumerate(headers4, 1):
            cell = ws4.cell(row=3, column=col_idx, value=h)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")

        for row_idx, txn in enumerate(txns, 4):
            ws4.cell(row=row_idx, column=1, value=txn.date).number_format = "YYYY-MM-DD"
            ws4.cell(row=row_idx, column=2, value=txn.store)
            ac = ws4.cell(row=row_idx, column=3, value=txn.amount)
            ac.number_format = currency_fmt
            ac.alignment = Alignment(horizontal="right")
            ws4.cell(row=row_idx, column=4, value=CATEGORY_NAMES.get(txn.category, txn.category))
            ws4.cell(row=row_idx, column=5, value=CARD_NAMES.get(txn.card, txn.card or "—"))
            ws4.cell(row=row_idx, column=6, value=txn.description or "")
            if row_idx % 2 == 0:
                for c in range(1, 7):
                    ws4.cell(row=row_idx, column=c).fill = PatternFill(
                        start_color="F2F2F2", end_color="F2F2F2", fill_type="solid"
                    )
            for c in range(1, 7):
                ws4.cell(row=row_idx, column=c).border = thin_border

        total_row = len(txns) + 4
        if txns:
            ws4.cell(row=total_row, column=1, value="합계").font = total_font
            ws4.cell(row=total_row, column=1).fill = total_fill
            tc = ws4.cell(row=total_row, column=3, value=sum(t.amount for t in txns))
            tc.number_format = currency_fmt
            tc.font = total_font
            tc.fill = total_fill
            tc.alignment = Alignment(horizontal="right")
            ws4.cell(row=total_row, column=2).fill = total_fill
            ws4.cell(row=total_row, column=4, value=f"{len(txns)}건").fill = total_fill
            ws4.cell(row=total_row, column=5).fill = total_fill
            ws4.cell(row=total_row, column=6).fill = total_fill

        _auto_fit_columns(ws4)

        # Save
        output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "reports")
        os.makedirs(output_dir, exist_ok=True)
        filename = f"예산현황_{year}_{month:02d}.xlsx"
        filepath = os.path.join(output_dir, filename)
        wb.save(filepath)
        return filepath

    finally:
        session.close()
