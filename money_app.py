"""돈 지킴이 (Money Guardian) — Gradio web interface."""

import os
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / ".env", override=True)

from datetime import date
import gradio as gr
from money_agent import MoneyAgent
from money_tools import (
    _get_month_total,
    _get_month_spending,
    _get_month_spending_by_card,
    _match_fixed_payments,
    _load_budget_targets,
    log_transaction,
    parse_bank_csv,
    parse_statement_images,
    save_imported_transactions,
    check_duplicates,
    export_monthly_transactions,
    export_budget_overview,
    CATEGORY_NAMES,
    FIXED_CATEGORY_NAMES,
    VARIABLE_CATEGORY_NAMES,
    CATEGORY_CHOICES_GROUPED,
    CARD_NAMES,
    STOP_USING_CARDS,
    WEEKLY_PAYOFF_CARDS,
    ACCOUNTS,
)
from merchants import (
    MERCHANT_CATEGORIES,
    get_all_merchants,
    save_custom_merchant,
    delete_custom_merchant,
    is_custom_merchant,
    _load_custom_merchants,
)
from database import init_db, get_session, Transaction

init_db()


def _migrate_if_needed():
    """One-time migration: rename old category keys to new ones."""
    RENAMES = {
        "parent2_coffee": "personal",
        "gas_transportation": "gas",
        "misc_variable": "misc",
    }
    session = get_session()
    try:
        for old_cat, new_cat in RENAMES.items():
            count = session.query(Transaction).filter(Transaction.category == old_cat).count()
            if count > 0:
                session.query(Transaction).filter(
                    Transaction.category == old_cat
                ).update({"category": new_cat})
                session.commit()
                print(f"Migration: {count} {old_cat} → {new_cat}")
    finally:
        session.close()


_migrate_if_needed()

# Global agent instance
_agent = None


def _get_agent() -> MoneyAgent:
    global _agent
    if _agent is None:
        _agent = MoneyAgent()
    return _agent


def _startup_message() -> str:
    """Build startup message based on current month's variable spending only."""
    session = get_session()
    try:
        today = date.today()
        spending = _get_month_spending(session, today.year, today.month)
        # Only count variable categories toward the $1,525 variable budget
        variable_total = sum(
            amt for cat, amt in spending.items()
            if cat in VARIABLE_CATEGORY_NAMES
        )
        if variable_total > 0:
            return (
                f"이번 달 변동비 현재 ${variable_total:,.0f} / $1,525 사용 중이에요.\n"
                "자세한 현황은 '예산 보여줘'라고 해주세요!"
            )
        else:
            return (
                "안녕하세요! 돈 지킴이예요 💰\n"
                "이번 달 아직 기록된 지출이 없어요.\n"
                "지출을 알려주시면 예산 관리 도와드릴게요!\n"
                "예: 코스트코에서 $142 썼어"
            )
    finally:
        session.close()


# ── Budget dashboard data builders ──────────────────────────────

def _build_budget_table():
    """Build full budget HTML showing all expense groups with payment tracking."""
    session = get_session()
    try:
        config = _load_budget_targets()
        today = date.today()
        spending = _get_month_spending(session, today.year, today.month)
        fixed_payments = _match_fixed_payments(session, today.year, today.month)

        month_label = today.strftime("%Y년 %m월")
        month_short = f"{today.month}월"

        # ── Compute overall fixed payment stats for summary bar ──
        FIXED_GROUPS = [
            ("🏠 필수 고정비 (협상 불가)", "fixed_loans"),
            ("💳 카드 최소 결제", "card_minimums"),
            ("⚡ 공과금", "utilities"),
            ("🛡️ 보험", "insurance"),
            ("👶 육아", "childcare"),
            ("📱 구독 서비스", "subscriptions"),
            ("🏡 홈서비스", "home_services"),
        ]

        total_fixed_items = 0
        total_paid_items = 0
        total_unpaid_budget = 0.0
        grand_fixed_budget = 0
        grand_fixed_paid = 0.0

        for _, yaml_key in FIXED_GROUPS:
            items = config.get(yaml_key, [])
            for idx, item in enumerate(items):
                total_fixed_items += 1
                budget_amt = item.get("amount", 0)
                grand_fixed_budget += budget_amt
                payment = fixed_payments.get((yaml_key, idx), {})
                paid = payment.get("amount_paid", 0.0)
                matched = payment.get("matched", False)
                grand_fixed_paid += paid
                if matched:
                    total_paid_items += 1
                else:
                    total_unpaid_budget += budget_amt

        # ── Summary bar at top ──
        paid_pct = (total_paid_items / total_fixed_items * 100) if total_fixed_items > 0 else 0
        unpaid_count = total_fixed_items - total_paid_items
        if paid_pct >= 100:
            bar_color = "#27ae60"
        elif paid_pct >= 60:
            bar_color = "#e67e22"
        else:
            bar_color = "#e74c3c"

        html = f"<h3>📊 {month_label} 전체 예산 현황</h3>"

        # Summary banner
        html += (
            f"<div style='margin:0 0 16px 0;padding:10px 14px;background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);"
            f"border-radius:8px;color:white;font-size:14px'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center'>"
            f"<span><strong>{month_short} 고정비:</strong> "
            f"{total_paid_items}/{total_fixed_items} 결제 완료 ({paid_pct:.0f}%)</span>"
        )
        if unpaid_count > 0:
            html += (
                f"<span style='background:rgba(255,255,255,0.2);padding:3px 10px;border-radius:12px'>"
                f"미결제 {unpaid_count}건: ${total_unpaid_budget:,.0f}</span>"
            )
        else:
            html += (
                f"<span style='background:rgba(255,255,255,0.2);padding:3px 10px;border-radius:12px'>"
                f"🎉 모든 고정비 결제 완료!</span>"
            )
        html += "</div>"

        # Progress bar inside banner
        html += (
            f"<div style='margin-top:8px;background:rgba(255,255,255,0.2);border-radius:4px;height:8px;width:100%'>"
            f"<div style='background:rgba(255,255,255,0.8);border-radius:4px;height:8px;width:{min(paid_pct, 100):.0f}%'></div>"
            f"</div>"
            f"</div>"
        )

        # ── Fixed expense groups with payment tracking ──
        for group_header, yaml_key in FIXED_GROUPS:
            items = config.get(yaml_key, [])
            if not items:
                continue

            group_budget = 0
            group_paid = 0.0
            group_paid_count = 0

            html += f"<h4 style='margin:14px 0 4px 0;font-size:14px'>{group_header}</h4>"
            html += (
                "<table style='width:100%;border-collapse:collapse;font-size:13px'>"
                "<thead><tr style='border-bottom:1px solid #ccc'>"
                "<th style='text-align:left;padding:2px 8px'>항목</th>"
                "<th style='text-align:right;padding:2px 8px'>예산</th>"
                "<th style='text-align:right;padding:2px 8px'>사용</th>"
                "<th style='text-align:center;padding:2px 8px;width:100px'>상태</th>"
                "</tr></thead><tbody>"
            )

            for idx, item in enumerate(items):
                name = item.get("name", "")
                budget_amt = item.get("amount", 0)
                is_autopay = item.get("autopay", False)
                payment = fixed_payments.get((yaml_key, idx), {})
                paid = payment.get("amount_paid", 0.0)
                matched = payment.get("matched", False)

                group_budget += budget_amt
                group_paid += paid

                if matched:
                    group_paid_count += 1
                    status = "✅ 결제 완료"
                    status_color = "#27ae60"
                    paid_display = f"${paid:,.2f}"
                    bar_w = 100
                elif is_autopay:
                    status = "🔄 자동이체"
                    status_color = "#3498db"
                    paid_display = "$0"
                    bar_w = 0
                else:
                    status = "❌ 미결제"
                    status_color = "#e74c3c"
                    paid_display = "$0"
                    bar_w = 0

                row_bg = "" if matched else "background:#fff5f5;" if not is_autopay else "background:#f0f7ff;"
                bar_color_row = "#27ae60" if matched else "#eee"

                html += (
                    f"<tr style='{row_bg}'>"
                    f"<td style='padding:3px 8px'>{name}</td>"
                    f"<td style='text-align:right;padding:3px 8px'>${budget_amt:,.0f}</td>"
                    f"<td style='text-align:right;padding:3px 8px;font-weight:bold;color:{status_color}'>{paid_display}</td>"
                    f"<td style='text-align:center;padding:3px 8px'>"
                    f"<span style='font-size:12px;color:{status_color}'>{status}</span>"
                    f"</td>"
                    f"</tr>"
                )

            # Group subtotal row
            group_item_count = len(items)
            html += (
                f"<tr style='border-top:1px solid #ddd'>"
                f"<td style='padding:3px 8px;font-weight:bold;color:#666'>소계</td>"
                f"<td style='text-align:right;padding:3px 8px;font-weight:bold;color:#666'>${group_budget:,.0f}</td>"
                f"<td style='text-align:right;padding:3px 8px;font-weight:bold;color:#666'>${group_paid:,.2f}</td>"
                f"<td style='text-align:center;padding:3px 8px;font-weight:bold;color:#666;font-size:12px'>"
                f"{group_paid_count}/{group_item_count} 결제</td>"
                f"</tr></tbody></table>"
            )

        # ── Fixed total ──
        html += (
            f"<div style='margin:12px 0;padding:8px 12px;background:#f0f0f0;border-radius:6px;"
            f"font-size:14px;font-weight:bold;display:flex;justify-content:space-between'>"
            f"<span>고정비 합계: ${grand_fixed_budget:,.0f}</span>"
            f"<span>결제 완료: ${grand_fixed_paid:,.2f}</span>"
            f"</div>"
        )

        # ── Variable spending section (tracked with progress bars) ──
        html += f"<h4 style='margin:18px 0 8px 0;font-size:15px'>🛒 변동비 (엄격 통제)</h4>"

        budgets = config.get("monthly_budgets", {})
        var_rows = []
        total_budget = 0
        total_spent = 0.0

        for cat, limits in budgets.items():
            monthly = limits.get("target", 0)
            spent = spending.get(cat, 0.0)
            remaining = monthly - spent
            pct = (spent / monthly * 100) if monthly > 0 else (100.0 if spent > 0 else 0.0)
            cat_name = CATEGORY_NAMES.get(cat, cat)

            if monthly == 0 and spent > 0:
                color = "#e74c3c"
                icon = "🚨"
            elif pct >= 100:
                color = "#e74c3c"
                icon = "🚨"
            elif pct >= 80:
                color = "#e67e22"
                icon = "⚠️"
            elif pct >= 70:
                color = "#f1c40f"
                icon = "🟡"
            else:
                color = "#27ae60"
                icon = "✅"

            bar_width = min(pct, 100)
            bar_html = (
                f'<div style="background:#eee;border-radius:4px;height:16px;width:100%">'
                f'<div style="background:{color};border-radius:4px;height:16px;width:{bar_width}%"></div>'
                f'</div>'
            )

            var_rows.append(
                f"<tr>"
                f"<td>{icon} {cat_name}</td>"
                f"<td style='text-align:right'>${monthly:,.0f}</td>"
                f"<td style='text-align:right;color:{color};font-weight:bold'>${spent:,.2f}</td>"
                f"<td style='text-align:right'>${remaining:,.2f}</td>"
                f"<td style='text-align:right'>{pct:.0f}%</td>"
                f"<td style='width:120px'>{bar_html}</td>"
                f"</tr>"
            )
            total_budget += monthly
            total_spent += spent

        total_remaining = total_budget - total_spent
        total_pct = (total_spent / total_budget * 100) if total_budget > 0 else 0

        html += (
            "<table style='width:100%;border-collapse:collapse;font-size:14px'>"
            "<thead><tr style='border-bottom:2px solid #333'>"
            "<th style='text-align:left'>카테고리</th>"
            "<th style='text-align:right'>예산</th>"
            "<th style='text-align:right'>사용</th>"
            "<th style='text-align:right'>남은</th>"
            "<th style='text-align:right'>%</th>"
            "<th>진행</th>"
            "</tr></thead><tbody>"
        )
        html += "".join(var_rows)

        total_color = "#e74c3c" if total_pct >= 100 else ("#e67e22" if total_pct >= 80 else "#27ae60")
        html += (
            f"<tr style='border-top:2px solid #333;font-weight:bold'>"
            f"<td>합계</td>"
            f"<td style='text-align:right'>${total_budget:,.0f}</td>"
            f"<td style='text-align:right;color:{total_color}'>${total_spent:,.2f}</td>"
            f"<td style='text-align:right'>${total_remaining:,.2f}</td>"
            f"<td style='text-align:right'>{total_pct:.0f}%</td>"
            f"<td></td>"
            f"</tr>"
        )
        html += "</tbody></table>"

        # ── Grand total summary ──
        income = config.get("income", {}).get("total", 0)
        grand_total = grand_fixed_budget + total_budget
        html += (
            f"<div style='margin:12px 0;padding:8px 12px;background:#e8f4fd;border-radius:6px;"
            f"font-size:14px'>"
            f"<strong>총 지출 예산: ${grand_total:,.0f}</strong> / "
            f"월 수입: ${income:,.0f} → "
            f"여유분: ${income - grand_total:,.0f}"
            f"</div>"
        )

        return html
    finally:
        session.close()


def _build_card_spending():
    """Build card-level spending HTML for the dashboard.

    Separates credit card spending from debit/checking transactions
    so checking account bill payments don't inflate the card view.
    """
    session = get_session()
    try:
        today = date.today()
        card_spending = _get_month_spending_by_card(session, today.year, today.month)

        if not card_spending:
            return "<p>이번 달 카드별 결제 내역이 없어요.</p>"

        # Split into credit card vs debit/checking
        cc_rows = []
        debit_total = 0.0
        debit_count = 0
        cc_total = 0.0

        for card_key, (total, count) in sorted(
            card_spending.items(), key=lambda x: x[1][0], reverse=True
        ):
            if card_key in ("debit", "cash"):
                debit_total += total
                debit_count += count
                continue

            card_display = CARD_NAMES.get(card_key, card_key)
            note = ""
            color = "#333"
            if card_key in STOP_USING_CARDS:
                note = " ⚠️ 사용 중단!"
                color = "#e74c3c"
            elif card_key in WEEKLY_PAYOFF_CARDS:
                note = " 📌 주간 정산"
                color = "#2980b9"
            cc_rows.append(
                f"<tr>"
                f"<td style='color:{color}'>{card_display}{note}</td>"
                f"<td style='text-align:right'>${total:,.2f}</td>"
                f"<td style='text-align:right'>{count}건</td>"
                f"</tr>"
            )
            cc_total += total

        html = ""

        # Credit card spending table
        if cc_rows:
            html += (
                f"<h3>💳 카드별 이번 달 결제 (합계: ${cc_total:,.2f})</h3>"
                "<table style='width:100%;border-collapse:collapse;font-size:14px'>"
                "<thead><tr style='border-bottom:2px solid #333'>"
                "<th style='text-align:left'>카드</th>"
                "<th style='text-align:right'>금액</th>"
                "<th style='text-align:right'>건수</th>"
                "</tr></thead><tbody>"
            )
            html += "".join(cc_rows)
            html += "</tbody></table>"

        # Debit/checking summary (compact, not a full table)
        if debit_total > 0:
            html += (
                f"<div style='margin-top:10px;padding:8px 12px;background:#f5f5f5;border-radius:6px;font-size:13px'>"
                f"🏦 체크카드/자동이체: ${debit_total:,.2f} ({debit_count}건)"
                f"<span style='color:#888;margin-left:8px'>— 고정비 자동이체 포함</span>"
                f"</div>"
            )

        if not cc_rows and debit_total == 0:
            html = "<p>이번 달 카드별 결제 내역이 없어요.</p>"

        return html
    finally:
        session.close()


def _build_debt_progress():
    """Build debt payoff HTML for the dashboard.

    Reads everything from config/budget_targets.yaml:
    - Overall progress bar
    - TABLE 1: Monthly payment plan (what to pay each month)
    - TABLE 2: Balance trajectory (balances after each payment)
    - Milestones (auto-checked against today's date)
    - Notes section
    """
    import re as _re
    config = _load_budget_targets()
    debts = config.get("debts", {})
    cards = debts.get("credit_cards", [])
    milestones = debts.get("milestones", [])
    payoff_plan = debts.get("payoff_plan", {})
    plan_months = payoff_plan.get("months", [])
    balance_items = payoff_plan.get("balance_items", [])
    plan_totals = payoff_plan.get("totals", {})
    plan_notes = payoff_plan.get("notes", [])
    phase_change = payoff_plan.get("phase_change_month", "")
    promo_expiry = payoff_plan.get("promo_expiry", "")

    if not cards:
        return "<p>카드 상환 정보가 없어요.</p>"

    today = date.today()

    def _bal(c):
        return c.get("balance", c.get("total_balance", 0))

    active_cards = [c for c in cards if _bal(c) > 0]
    dead_cards = [c for c in cards if _bal(c) == 0]
    current_active_debt = sum(_bal(c) for c in active_cards)

    # ── Original debt from YAML ──
    original_debt = debts.get("original_total", 0)
    if original_debt == 0:
        for ms in milestones:
            celeb = ms.get("celebration_ko", "")
            match = _re.search(r'\$([0-9,]+)\s*→\s*\$0', celeb)
            if match:
                original_debt = float(match.group(1).replace(",", ""))
                break
    if original_debt == 0:
        original_debt = current_active_debt

    paid_off = original_debt - current_active_debt
    progress_pct = (paid_off / original_debt * 100) if original_debt > 0 else 0

    # ── Build HTML ──
    html = "<h3>💳 카드 상환 현황</h3>"

    # ── Overall progress bar ──
    bar_color = "#27ae60" if progress_pct >= 50 else "#e67e22"
    html += (
        "<div style='margin:0 0 16px 0;padding:12px 14px;"
        "background:linear-gradient(135deg,#1a1a2e 0%,#16213e 100%);"
        "border-radius:10px;color:white'>"
        "<div style='display:flex;justify-content:space-between;align-items:center;margin-bottom:8px'>"
        f"<span style='font-size:15px;font-weight:bold'>카드 빚 상환: "
        f"${current_active_debt:,.0f} 남음 ({progress_pct:.0f}% 청산)</span>"
        f"<span style='font-size:13px;opacity:0.8'>"
        f"${original_debt:,.0f} 중 ${paid_off:,.0f} 청산!</span>"
        "</div>"
        "<div style='background:rgba(255,255,255,0.15);border-radius:6px;height:20px;width:100%;overflow:hidden'>"
        f"<div style='background:linear-gradient(90deg,{bar_color},#2ecc71);border-radius:6px;"
        f"height:20px;width:{min(max(progress_pct, 2), 100):.0f}%;transition:width 0.5s;"
        "display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:bold'>"
    )
    if progress_pct >= 15:
        html += f"${paid_off:,.0f} 청산"
    html += (
        "</div></div>"
        "<div style='display:flex;justify-content:space-between;margin-top:6px;font-size:12px;opacity:0.7'>"
        f"<span>남은 잔액: ${current_active_debt:,.0f}</span>"
        f"<span>청산 카드: {len(dead_cards)}장 ✅</span>"
        "</div>"
        "</div>"
    )

    # ── Dead cards summary (compact) ──
    if dead_cards:
        html += (
            "<div style='margin:0 0 12px;padding:6px 12px;background:#e8f5e9;"
            "border-radius:6px;font-size:13px'>"
            f"<strong>✅ 청산 완료 ({len(dead_cards)}장):</strong> "
        )
        dead_names = [c["name"] for c in dead_cards]
        html += ", ".join(dead_names)
        html += "</div>"

    today_month = today.strftime("%Y-%m")

    # ═══════════════════════════════════════════
    # TABLE 1: 💳 매달 납부할 금액
    # ═══════════════════════════════════════════
    if plan_months:
        th = "padding:5px 8px;font-size:12px;border-bottom:2px solid #333;white-space:nowrap"
        td = "padding:4px 8px;font-size:12px;border-bottom:1px solid #eee"
        tdr = f"{td};text-align:right"

        html += (
            "<h4 style='margin:18px 0 6px'>💳 매달 납부할 금액</h4>"
            "<div style='overflow-x:auto'>"
            "<table style='width:100%;border-collapse:collapse;min-width:520px'>"
            "<thead><tr style='background:#f8f9fa'>"
            f"<th style='{th};text-align:left'>월</th>"
            f"<th style='{th};text-align:left'>메모</th>"
            f"<th style='{th};text-align:right'>예산</th>"
            f"<th style='{th};text-align:right'>Card B</th>"
            f"<th style='{th};text-align:right'>Card C</th>"
            f"<th style='{th};text-align:right'>Card A</th>"
            "</tr></thead><tbody>"
        )

        prev_budget = 0

        for m in plan_months:
            month_key = m["month"]
            label = m["label"]
            extra_label = m.get("extra_label", "")
            total_budget = m["total_budget"]
            payments = m["payments"]
            card_b = payments.get("card_b", 0)
            card_c = payments.get("card_c", 0)
            card_a = payments.get("card_a", 0)

            is_current = month_key == today_month
            is_past = month_key < today_month
            is_phase_change = month_key == phase_change

            # Row background
            row_bg = ""
            row_extra_style = ""
            if is_current:
                row_bg = "background:#fff3cd;"
            elif is_past:
                row_bg = "background:#f0f0f0;color:#999;"

            # Phase change: add top border
            if is_phase_change:
                row_extra_style = "border-top:3px solid #3498db;"

            # Find the largest payment (avalanche target) — bold it
            max_payment = max(card_b, card_c, card_a)

            def _fmt_pay(val):
                if val == 0:
                    return f"<td style='{tdr};color:#ccc'>—</td>"
                bold = "font-weight:bold;color:#c0392b;" if val == max_payment and max_payment > 0 else ""
                return f"<td style='{tdr};{bold}'>${val:,}</td>"

            # Memo column: show extra income or phase change
            memo = ""
            if extra_label:
                if "정규직" in extra_label:
                    memo = f"<span style='color:#3498db;font-weight:bold'>💼 {extra_label}</span>"
                elif "프로모" in extra_label:
                    memo = f"<span style='color:#e74c3c;font-weight:bold'>{extra_label}</span>"
                elif extra_label.startswith("+"):
                    memo = f"<span style='color:#27ae60;font-weight:bold'>{extra_label}</span>"
                else:
                    memo = extra_label

            html += (
                f"<tr style='{row_bg}{row_extra_style}'>"
                f"<td style='{td};font-weight:bold;white-space:nowrap'>{label}</td>"
                f"<td style='{td};font-size:11px'>{memo}</td>"
                f"<td style='{tdr};font-weight:bold'>${total_budget:,}</td>"
                f"{_fmt_pay(card_b)}"
                f"{_fmt_pay(card_c)}"
                f"{_fmt_pay(card_a)}"
                "</tr>"
            )

            prev_budget = total_budget

        html += "</tbody></table></div>"

    # ═══════════════════════════════════════════
    # TABLE 2: 📉 잔액 변화 (납부 후)
    # ═══════════════════════════════════════════
    if balance_items and plan_months:
        num_months = len(plan_months)
        th2 = "padding:4px 4px;font-size:11px;border-bottom:2px solid #333;white-space:nowrap;text-align:center"
        td2 = "padding:3px 4px;font-size:11px;border-bottom:1px solid #eee"
        tdr2 = f"{td2};text-align:right"

        html += (
            "<h4 style='margin:18px 0 6px'>📉 잔액 변화 (납부 후)</h4>"
            "<div style='overflow-x:auto'>"
            "<table style='width:100%;border-collapse:collapse;min-width:800px'>"
            "<thead><tr style='background:#f8f9fa'>"
            f"<th style='{th2};text-align:left;min-width:90px'>항목</th>"
            f"<th style='{th2}'>시작</th>"
        )

        # Month column headers — show abbreviated month + year indicator for year changes
        for i, m in enumerate(plan_months):
            month_key = m["month"]
            parts = m["label"].split()
            short_month = parts[0][:3]  # "Apr", "May", etc.
            year_suffix = ""
            if i == 0 or (i > 0 and plan_months[i - 1]["month"][:4] != month_key[:4]):
                year_suffix = f"<br><span style='font-size:9px;color:#888'>{month_key[:4]}</span>"

            # Phase change column: blue header
            is_phase = month_key == phase_change
            # Promo expiry column: red header
            is_promo_deadline = month_key == promo_expiry
            hdr_style = th2
            if is_phase:
                hdr_style += ";background:#d6eaf8;color:#2c3e50"
            elif is_promo_deadline:
                hdr_style += ";background:#fadbd8;color:#922b21"

            html += f"<th style='{hdr_style}'>{short_month}{year_suffix}</th>"

        html += "</tr></thead><tbody>"

        # Each balance item row
        for item in balance_items:
            label = item["label"]
            start = item["start"]
            balances = item.get("balances", [])
            payoff_idx = item.get("payoff_month", -1)
            is_promo = item.get("is_promo", False)
            promo_end = item.get("promo_end", "")

            row_bg = "background:#f7fdf7;" if is_promo else ""

            html += f"<tr style='{row_bg}'>"
            html += f"<td style='{td2};font-weight:bold;white-space:nowrap'>{label}</td>"
            html += f"<td style='{tdr2}'>${start:,}</td>"

            for i in range(num_months):
                bal = balances[i] if i < len(balances) else 0
                month_key = plan_months[i]["month"]

                if i == payoff_idx and bal == 0:
                    # PAY OFF cell
                    html += (
                        f"<td style='{tdr2};background:#c0392b;color:white;"
                        "font-weight:bold;text-align:center'>PAY OFF</td>"
                    )
                elif bal == 0 and i > payoff_idx and payoff_idx >= 0:
                    # After payoff — muted
                    html += f"<td style='{tdr2};background:#fce4e4;color:#ccc'>$0</td>"
                elif is_promo and bal > 0:
                    # Promo balance: green before expiry, yellow/orange after
                    if promo_expiry and month_key > promo_expiry:
                        html += f"<td style='{tdr2};background:#fff3cd;color:#856404'>${bal:,}</td>"
                    else:
                        html += f"<td style='{tdr2};background:#e8f5e9'>${bal:,}</td>"
                else:
                    html += f"<td style='{tdr2}'>${bal:,}</td>"

            html += "</tr>"

        # Total row
        total_start = plan_totals.get("start", 0)
        total_balances = plan_totals.get("balances", [])
        html += (
            f"<tr style='border-top:2px solid #333;background:#f8f9fa'>"
            f"<td style='{td2};font-weight:bold'>총 잔액</td>"
            f"<td style='{tdr2};font-weight:bold'>${total_start:,}</td>"
        )
        for i in range(num_months):
            bal = total_balances[i] if i < len(total_balances) else 0
            if bal == 0:
                html += (
                    f"<td style='{tdr2};background:#27ae60;color:white;"
                    "font-weight:bold;text-align:center'>ZERO! 🎊</td>"
                )
            else:
                html += f"<td style='{tdr2};font-weight:bold'>${bal:,}</td>"
        html += "</tr>"

        html += "</tbody></table></div>"

    # ═══════════════════════════════════════════
    # MILESTONES
    # ═══════════════════════════════════════════
    if milestones:
        html += "<h4 style='margin:18px 0 6px'>🎯 마일스톤</h4>"
        html += "<div style='font-size:13px;line-height:1.8'>"

        for ms in milestones:
            ms_date = str(ms["date"])
            ms_cmp = ms_date[:7] if len(ms_date) >= 7 else ms_date

            is_done = ms.get("status", "").startswith("✅") or ms_cmp <= today_month
            check = "✅" if is_done else "⬜"

            event = ms.get("event", "")
            style = "color:#888" if is_done else ""

            html += f"<div style='{style}'>{check} <strong>{ms_date}:</strong> {event}</div>"

        html += "</div>"

    # ── Final goal ──
    final_goal = ""
    for ms in reversed(milestones):
        if ms.get("cards_remaining") == 0:
            dt = str(ms.get("date", ""))
            final_goal = f"🎯 목표: {dt}까지 카드 빚 전액 청산! 할 수 있어요! 💪"
            break
    if not final_goal:
        final_goal = "💪 할 수 있어요!"
    html += f"<p style='font-weight:bold;text-align:center;margin:14px 0;font-size:15px'>{final_goal}</p>"

    # ═══════════════════════════════════════════
    # NOTES
    # ═══════════════════════════════════════════
    if plan_notes:
        html += "<div style='margin:8px 0;padding:10px 14px;background:#f0f4f8;border-radius:8px;font-size:12px;color:#555'>"
        html += "<strong>📝 참고</strong><ul style='margin:4px 0 0;padding-left:18px'>"
        for note in plan_notes:
            html += f"<li>{note}</li>"
        html += "</ul></div>"

    return html


def refresh_dashboard():
    """Refresh all dashboard components."""
    return _build_budget_table(), _build_card_spending(), _build_debt_progress()


# ── App ─────────────────────────────────────────────────────────

if not os.environ.get("ANTHROPIC_API_KEY"):
    print("\n⚠️  ANTHROPIC_API_KEY 환경변수가 설정되지 않았어요!")
    print("실행 전에 다음을 실행해주세요:")
    print('  export ANTHROPIC_API_KEY="your-key-here"\n')

startup_note = _startup_message()

with gr.Blocks(title="💰 돈 지킴이 — Budget Tracker", fill_height=True) as demo:
    gr.Markdown("# 💰 돈 지킴이 — Budget Tracker")

    with gr.Tabs() as tabs:
        # ── Tab 1: Chat ─────────────────────────────
        with gr.Tab("💬 Chat"):
            gr.Markdown(f"**{startup_note}**")

            chatbot = gr.Chatbot(label="돈 지킴이", scale=1)
            msg = gr.Textbox(
                placeholder="지출을 알려주세요! (예: 코스트코에서 $142 썼어)",
                label="메시지",
                autofocus=True,
            )

            with gr.Row():
                gr.Examples(
                    examples=[
                        "안녕!",
                        "코스트코에서 $142 썼어 (debit)",
                        "이번 달 얼마 썼어?",
                        "예산 어떻게 돼?",
                        "DoorDash로 $25 썼어",
                        "카드 상환 현황",
                        "오늘 지출: Publix $45, Amazon $67, Racetrac $30",
                    ],
                    inputs=msg,
                )

            # ── Quick Log Bar ──────────────────────────
            gr.Markdown("---")
            gr.Markdown("**빠른 기록**")

            quick_store = gr.Radio(
                choices=["Costco", "Publix", "Walmart", "Korean Grocery", "Amazon", "DoorDash", "Racetrac"],
                label="가맹점",
            )
            with gr.Row():
                quick_amount = gr.Number(label="금액 ($)", precision=2)
                quick_card = gr.Dropdown(
                    choices=[(v, k) for k, v in CARD_NAMES.items()],
                    label="카드",
                    value="debit",
                )
                quick_save_btn = gr.Button("💾 저장", variant="primary", size="sm")

            quick_result = gr.HTML(value="")

            def quick_log(store, amount, card):
                """Save a quick-logged transaction."""
                if not store:
                    return "<p style='color:#e74c3c'>가맹점을 선택해주세요.</p>"
                if not amount or amount <= 0:
                    return "<p style='color:#e74c3c'>금액을 입력해주세요.</p>"

                today_str = date.today().strftime("%Y-%m-%d")
                result = log_transaction(
                    date_str=today_str,
                    amount=float(amount),
                    store=store,
                    card=card if card else None,
                )
                return f"<div style='padding:8px;background:#d4edda;border-radius:6px'>{result.replace(chr(10), '<br>')}</div>"

            quick_save_btn.click(
                fn=quick_log,
                inputs=[quick_store, quick_amount, quick_card],
                outputs=[quick_result],
            )

            def user_submit(user_message, history):
                text = user_message.get("text", "") if isinstance(user_message, dict) else str(user_message)
                if not text.strip():
                    return "", history
                history = history + [{"role": "user", "content": text}]
                return "", history

            def bot_respond(history):
                if not history:
                    return history
                last_user_msg = history[-1]["content"]
                try:
                    agent = _get_agent()
                    response = agent.chat(last_user_msg)
                except ValueError as e:
                    response = str(e)
                except Exception as e:
                    response = f"오류가 발생했어요: {str(e)}"
                history = history + [{"role": "assistant", "content": response}]
                return history

            msg.submit(
                fn=user_submit,
                inputs=[msg, chatbot],
                outputs=[msg, chatbot],
            ).then(
                fn=bot_respond,
                inputs=[chatbot],
                outputs=[chatbot],
            )

        # ── Tab 2: Budget Dashboard ─────────────────
        with gr.Tab("📊 Budget"):
            with gr.Row():
                refresh_btn = gr.Button("🔄 새로고침", size="sm", scale=2)
                export_txn_btn = gr.Button("📥 이번 달 지출 내역 (Excel)", size="sm", variant="secondary", scale=3)
                export_budget_btn = gr.Button("📥 예산 현황 (Excel)", size="sm", variant="secondary", scale=3)
            export_result_html = gr.HTML(value="")
            export_file = gr.File(label="다운로드", visible=False)

            budget_html = gr.HTML(value=_build_budget_table)
            card_html = gr.HTML(value=_build_card_spending)
            debt_html = gr.HTML(value=_build_debt_progress)

            def _do_export_transactions():
                """Generate and return monthly transactions Excel file."""
                try:
                    filepath = export_monthly_transactions()
                    filename = os.path.basename(filepath)
                    return (
                        f"<div style='padding:8px;background:#d4edda;border-radius:6px'>"
                        f"✅ <strong>{filename}</strong> 생성 완료! 아래에서 다운로드하세요.</div>",
                        gr.update(value=filepath, visible=True),
                    )
                except Exception as e:
                    return (
                        f"<div style='padding:8px;background:#f8d7da;border-radius:6px'>"
                        f"❌ 오류: {e}</div>",
                        gr.update(visible=False),
                    )

            def _do_export_budget():
                """Generate and return budget overview Excel file."""
                try:
                    filepath = export_budget_overview()
                    filename = os.path.basename(filepath)
                    return (
                        f"<div style='padding:8px;background:#d4edda;border-radius:6px'>"
                        f"✅ <strong>{filename}</strong> 생성 완료! 아래에서 다운로드하세요.</div>",
                        gr.update(value=filepath, visible=True),
                    )
                except Exception as e:
                    return (
                        f"<div style='padding:8px;background:#f8d7da;border-radius:6px'>"
                        f"❌ 오류: {e}</div>",
                        gr.update(visible=False),
                    )

            refresh_btn.click(
                fn=refresh_dashboard,
                outputs=[budget_html, card_html, debt_html],
            )
            export_txn_btn.click(
                fn=_do_export_transactions,
                outputs=[export_result_html, export_file],
            )
            export_budget_btn.click(
                fn=_do_export_budget,
                outputs=[export_result_html, export_file],
            )

        # ── Tab 3: Import (CSV + Screenshot) ─────────────────────────
        with gr.Tab("📥 Import"):
            # ── Account selector (shared by both methods) ──
            account_choices = [(info["name"], key) for key, info in ACCOUNTS.items()]
            account_select = gr.Dropdown(
                choices=account_choices,
                label="어떤 계좌 내역이에요?",
                info="가져올 계좌를 먼저 선택하세요",
            )

            # ── Dual import methods side by side ──
            with gr.Row():
                # ── METHOD 1: CSV 파일 업로드 ──
                with gr.Column():
                    gr.Markdown("### 📄 CSV 파일 업로드")
                    gr.Markdown("은행에서 다운로드한 CSV 파일을 올려주세요.")
                    csv_file = gr.File(label="CSV 파일", file_types=[".csv"])
                    csv_parse_btn = gr.Button("📄 미리보기", variant="secondary")

                # ── METHOD 2: 명세서 스크린샷 ──
                with gr.Column():
                    gr.Markdown("### 📸 스크린샷 업로드")
                    gr.Markdown("명세서 스크린샷을 올려주세요. 여러 장 가능!")
                    stmt_images = gr.File(
                        label="명세서 이미지",
                        file_types=[".png", ".jpg", ".jpeg", ".webp", ".pdf"],
                        file_count="multiple",
                    )
                    stmt_parse_btn = gr.Button("🔍 분석하기", variant="secondary")

            # ── Shared results area ──
            import_status = gr.HTML(value="")
            import_parsed_state = gr.State(value=[])
            import_preview_html = gr.HTML(value="")
            with gr.Row():
                import_save_btn = gr.Button("💾 저장", variant="primary", visible=False, scale=2)
                import_cancel_btn = gr.Button("취소", variant="secondary", visible=False, scale=1)
            import_save_result = gr.HTML(value="")

            # Hidden bridge for JS → Python data transfer
            import_bridge = gr.Textbox(visible=False, elem_id="import-bridge")
            # Mapping prompt UI (shown after save when categories were changed)
            import_mapping_html = gr.HTML(value="", visible=False)
            import_mapping_state = gr.State(value=[])  # list of {keyword, category, store}
            with gr.Row(visible=False) as mapping_prompt_row:
                mapping_add_btn = gr.Button("✅ 모두 매핑 추가", variant="primary", scale=2)
                mapping_skip_btn = gr.Button("건너뛰기", variant="secondary", scale=1)

            # ── Helper: build summary banner ──
            def _build_import_summary(result_dict, is_checking):
                """Build an HTML summary banner from parse results."""
                account_name = result_dict.get("account_name", "Unknown")
                purchases_count = result_dict.get("purchases_count", 0)
                purchases_total = result_dict.get("purchases_total", 0)
                payments_count = result_dict.get("payments_count", 0)
                payments_total = result_dict.get("payments_total", 0)
                excluded_transfers = result_dict.get("excluded_transfers", 0)
                excluded_payroll = result_dict.get("excluded_payroll", 0)
                excluded_interest = result_dict.get("excluded_interest", 0)
                errors = result_dict.get("errors", [])

                parts = [f"<strong>💳 {account_name}</strong>"]

                if is_checking:
                    parts.append(f"지출 {purchases_count}건: ${purchases_total:,.2f}")
                    if payments_count:
                        parts.append(f"입금/기타 {payments_count}건: ${payments_total:,.2f} (제외)")
                    if excluded_transfers:
                        parts.append(f"🔄 계좌 이체 {excluded_transfers}건 제외됨")
                    if excluded_payroll:
                        parts.append(f"💰 급여 입금 {excluded_payroll}건 제외됨")
                else:
                    parts.append(f"구매 {purchases_count}건: ${purchases_total:,.2f}")
                    if payments_count:
                        parts.append(f"결제 {payments_count}건: -${payments_total:,.2f} (제외)")
                    if excluded_interest:
                        parts.append(f"이자 {excluded_interest}건 제외됨")

                if errors:
                    for err in errors:
                        parts.append(f"⚠️ {err}")

                txn_count = len(result_dict.get("transactions", []))
                if txn_count:
                    parts.append(f"<br><strong>✅ 임포트할 항목 {txn_count}건 — 확인해주세요</strong>")
                else:
                    parts.append("거래 내역을 찾지 못했어요.")

                return "<br>".join(parts)

            # ── Helper: confidence detection ──
            def _get_confidence(store_name):
                """Return confidence level: 'high', 'guessed', or 'none'."""
                if not store_name:
                    return "none"
                name_lower = store_name.lower()
                all_merchants = get_all_merchants()
                for keyword in all_merchants:
                    if keyword in name_lower:
                        return "high"
                return "none"

            # ── Helper: build interactive preview table ──
            def _build_preview_table(transactions):
                """Build interactive HTML preview table with dropdowns, checkboxes, sort, filter."""
                if not transactions:
                    return ""

                # ── Confidence stats ──
                high_count = 0
                none_count = 0
                for txn in transactions:
                    conf = _get_confidence(txn["store"])
                    if conf == "high":
                        high_count += 1
                    else:
                        none_count += 1
                total_count = len(transactions)
                total_amount = sum(t["amount"] for t in transactions)
                dup_count = sum(1 for t in transactions if t.get("is_duplicate"))

                # ── Summary bar ──
                summary_html = (
                    f"<div id='import-summary-bar' style='padding:10px 14px;background:#f0f4ff;border-radius:8px;margin-bottom:10px;font-size:14px;display:flex;gap:16px;align-items:center;flex-wrap:wrap'>"
                    f"<strong>총 {total_count}건</strong>"
                    f"<span style='color:#27ae60'>✅ 자동분류 {high_count}건</span>"
                    f"<span style='color:#e74c3c'>❌ 미분류 {none_count}건</span>"
                    f"<span style='color:#555'>합계: ${total_amount:,.2f}</span>"
                )
                if dup_count > 0:
                    summary_html += (
                        f"<span style='color:#e67e22;font-weight:bold'>🔁 중복 {dup_count}건 (체크 해제됨)</span>"
                    )
                summary_html += (
                    f"<button id='filter-misc-btn' onclick='window._toggleMiscFilter()' "
                    f"style='margin-left:auto;padding:4px 12px;border:1px solid #ccc;border-radius:4px;background:#fff;cursor:pointer;font-size:12px'>"
                    f"🔍 미분류만 보기</button>"
                    f"</div>"
                )

                # ── Build category <option> groups ──
                fixed_opts = ""
                for key, name in FIXED_CATEGORY_NAMES.items():
                    fixed_opts += f'<option value="{key}">{name}</option>'
                variable_opts = ""
                for key, name in VARIABLE_CATEGORY_NAMES.items():
                    variable_opts += f'<option value="{key}">{name}</option>'

                cat_options_html = (
                    f'<optgroup label="── 고정비 ──">{fixed_opts}</optgroup>'
                    f'<optgroup label="── 변동비 ──">{variable_opts}</optgroup>'
                    f'<optgroup label="── 기타 ──"><option value="__exclude__">❌ 제외</option></optgroup>'
                )

                # ── Table rows ──
                rows_html = ""
                for i, txn in enumerate(transactions):
                    conf = _get_confidence(txn["store"])
                    cat = txn["category"]
                    card_display = CARD_NAMES.get(txn.get("card", ""), "—") if txn.get("card") else "—"
                    is_dup = txn.get("is_duplicate", False)

                    # Color coding — duplicates get yellow, overriding confidence colors
                    if is_dup:
                        bg = "#fff3cd"
                        border_color = "#e67e22"
                    elif conf == "high":
                        bg = "#eafaea"
                        border_color = "#27ae60"
                    else:
                        bg = "#fdecea"
                        border_color = "#e74c3c"

                    status_label = "🔁 중복" if is_dup else "새 거래"

                    # Build the select with current category selected
                    select_html = f'<select id="cat-{i}" data-idx="{i}" class="import-cat-select" style="font-size:12px;padding:2px 4px;border-radius:4px;border:1px solid {border_color};background:{bg}">'
                    # Add options with selection
                    for key, name in FIXED_CATEGORY_NAMES.items():
                        sel = ' selected' if key == cat else ''
                        select_html += f'<option value="{key}"{sel}>{name}</option>'
                    for key, name in VARIABLE_CATEGORY_NAMES.items():
                        sel = ' selected' if key == cat else ''
                        select_html += f'<option value="{key}"{sel}>{name}</option>'
                    sel_exclude = ' selected' if cat == '__exclude__' else ''
                    select_html += f'<option value="__exclude__"{sel_exclude}>❌ 제외</option>'
                    select_html += '</select>'

                    checked = "" if is_dup else "checked"
                    misc_class = " misc-row" if conf == "none" else ""
                    dup_class = " dup-row" if is_dup else ""

                    rows_html += (
                        f'<tr data-idx="{i}" data-conf="{conf}" class="import-row{misc_class}{dup_class}" '
                        f'style="border-bottom:1px solid #eee">'
                        f'<td style="padding:4px 6px"><input type="checkbox" class="import-chk" data-idx="{i}" {checked}></td>'
                        f'<td style="padding:4px 6px" data-sort="date">{txn["date"]}</td>'
                        f'<td style="padding:4px 6px" data-sort="store">{txn["store"]}</td>'
                        f'<td style="padding:4px 6px;text-align:right" data-sort="amount">${txn["amount"]:.2f}</td>'
                        f'<td style="padding:4px 6px">{select_html}</td>'
                        f'<td style="padding:4px 6px" data-sort="card">{card_display}</td>'
                        f'<td style="padding:4px 6px;font-size:11px;color:{"#e67e22" if is_dup else "#27ae60"}">{status_label}</td>'
                        f'</tr>'
                    )

                # ── Full table HTML ──
                table_html = (
                    "<table id='import-table' style='width:100%;border-collapse:collapse;font-size:13px'>"
                    "<thead><tr style='border-bottom:2px solid #333;cursor:pointer;user-select:none'>"
                    "<th style='padding:4px 6px;width:30px'><input type='checkbox' id='import-chk-all' checked onclick='window._toggleAllChk(this)'></th>"
                    "<th style='text-align:left;padding:4px 6px' onclick='window._sortTable(1)'>날짜 ⇅</th>"
                    "<th style='text-align:left;padding:4px 6px' onclick='window._sortTable(2)'>가맹점 ⇅</th>"
                    "<th style='text-align:right;padding:4px 6px' onclick='window._sortTable(3)'>금액 ⇅</th>"
                    "<th style='text-align:left;padding:4px 6px'>카테고리</th>"
                    "<th style='text-align:left;padding:4px 6px' onclick='window._sortTable(5)'>카드 ⇅</th>"
                    "<th style='text-align:left;padding:4px 6px'>상태</th>"
                    "</tr></thead>"
                    f"<tbody>{rows_html}</tbody>"
                    "</table>"
                )

                # ── JavaScript for sorting, filtering, data collection ──
                js_code = """
<script>
(function() {
    var _miscFilterActive = false;
    var _sortCol = -1;
    var _sortAsc = true;

    window._toggleMiscFilter = function() {
        _miscFilterActive = !_miscFilterActive;
        var btn = document.getElementById('filter-misc-btn');
        var rows = document.querySelectorAll('#import-table tbody tr.import-row');
        if (_miscFilterActive) {
            btn.textContent = '🔍 전체 보기';
            btn.style.background = '#fff3cd';
            rows.forEach(function(r) {
                if (!r.classList.contains('misc-row')) r.style.display = 'none';
            });
        } else {
            btn.textContent = '🔍 미분류만 보기';
            btn.style.background = '#fff';
            rows.forEach(function(r) { r.style.display = ''; });
        }
    };

    window._toggleAllChk = function(masterChk) {
        var checks = document.querySelectorAll('.import-chk');
        checks.forEach(function(c) { c.checked = masterChk.checked; });
    };

    window._sortTable = function(colIdx) {
        var table = document.getElementById('import-table');
        if (!table) return;
        var tbody = table.querySelector('tbody');
        var rows = Array.from(tbody.querySelectorAll('tr.import-row'));
        if (_sortCol === colIdx) { _sortAsc = !_sortAsc; } else { _sortCol = colIdx; _sortAsc = true; }
        rows.sort(function(a, b) {
            var aVal = a.cells[colIdx] ? a.cells[colIdx].textContent.trim() : '';
            var bVal = b.cells[colIdx] ? b.cells[colIdx].textContent.trim() : '';
            // numeric sort for amount column
            if (colIdx === 3) {
                var aNum = parseFloat(aVal.replace(/[$,]/g, '')) || 0;
                var bNum = parseFloat(bVal.replace(/[$,]/g, '')) || 0;
                return _sortAsc ? aNum - bNum : bNum - aNum;
            }
            return _sortAsc ? aVal.localeCompare(bVal) : bVal.localeCompare(aVal);
        });
        rows.forEach(function(r) { tbody.appendChild(r); });
    };

    // Collect all import edits → JSON string
    window._collectImportData = function() {
        var rows = document.querySelectorAll('#import-table tbody tr.import-row');
        var result = [];
        rows.forEach(function(r) {
            var idx = parseInt(r.getAttribute('data-idx'));
            var chk = r.querySelector('.import-chk');
            var sel = r.querySelector('.import-cat-select');
            if (!chk || !sel) return;
            result.push({
                idx: idx,
                included: chk.checked,
                category: sel.value,
                original_conf: r.getAttribute('data-conf')
            });
        });
        return JSON.stringify(result);
    };

    // Auto-sync table state to hidden bridge textbox
    function _syncBridge() {
        var el = document.querySelector('#import-bridge textarea') || document.querySelector('#import-bridge input');
        if (!el) return;
        var data = window._collectImportData();
        var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
                  || Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
        if (el.tagName === 'TEXTAREA') {
            setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
        }
        setter.call(el, data);
        el.dispatchEvent(new Event('input', { bubbles: true }));
    }

    // Sync on any checkbox or select change in the import table
    document.addEventListener('change', function(e) {
        if (e.target.classList.contains('import-chk') || e.target.classList.contains('import-cat-select')
            || e.target.id === 'import-chk-all') {
            _syncBridge();
        }
    });

    // Initial sync after table renders
    setTimeout(_syncBridge, 200);
})();
</script>
"""

                return summary_html + table_html + js_code

            # ── CSV parse callback ──
            def preview_csv(file, account_key):
                """Parse uploaded CSV and show preview."""
                import traceback as _tb
                try:
                    return _do_preview_csv(file, account_key)
                except Exception as e:
                    _tb.print_exc()
                    return (
                        f"<p style='color:#e74c3c'>❌ 파싱 오류: {type(e).__name__}: {e}</p>",
                        [], "", gr.update(visible=False), gr.update(visible=False),
                    )

            def _do_preview_csv(file, account_key):
                if file is None:
                    return "파일을 업로드해주세요.", [], "", gr.update(visible=False), gr.update(visible=False)
                if not account_key:
                    return "⚠️ 먼저 계좌를 선택해주세요.", [], "", gr.update(visible=False), gr.update(visible=False)

                with open(file.name, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()

                account = ACCOUNTS.get(account_key, {})
                is_checking = account.get("type") == "checking"

                result = parse_bank_csv(content, account_key=account_key)

                transactions = result["transactions"]
                if not transactions:
                    summary = _build_import_summary(result, is_checking)
                    return (
                        summary,
                        [],
                        "<p style='color:#e74c3c'>CSV에서 거래 내역을 찾지 못했어요. 형식을 확인해주세요.</p>",
                        gr.update(visible=False),
                        gr.update(visible=False),
                    )

                # Check for duplicates against existing DB transactions
                transactions = check_duplicates(transactions)

                summary = _build_import_summary(result, is_checking)
                preview = _build_preview_table(transactions)

                return (
                    summary,
                    transactions,
                    preview,
                    gr.update(visible=True),
                    gr.update(visible=True),
                )

            # ── Screenshot parse callback ──
            def parse_screenshots(files, account_key):
                """Parse uploaded statement screenshots."""
                if not files:
                    return "이미지를 업로드해주세요.", [], "", gr.update(visible=False), gr.update(visible=False)
                if not account_key:
                    return "⚠️ 먼저 계좌를 선택해주세요.", [], "", gr.update(visible=False), gr.update(visible=False)

                api_key = os.environ.get("ANTHROPIC_API_KEY", "")
                if not api_key:
                    return (
                        "<p style='color:#e74c3c'>ANTHROPIC_API_KEY가 설정되지 않았어요.</p>",
                        [], "", gr.update(visible=False), gr.update(visible=False),
                    )

                image_paths = [f.name for f in files]
                account = ACCOUNTS.get(account_key, {})
                is_checking = account.get("type") == "checking"

                result = parse_statement_images(
                    image_paths, api_key, account_key=account_key,
                )

                transactions = result["transactions"]
                if not transactions:
                    summary = _build_import_summary(result, is_checking)
                    err_msg = "이미지를 읽기 어려워요. CSV 파일로 시도해보세요."
                    return (
                        summary,
                        [],
                        f"<p style='color:#e74c3c'>{err_msg}</p>",
                        gr.update(visible=False),
                        gr.update(visible=False),
                    )

                # Check for duplicates against existing DB transactions
                transactions = check_duplicates(transactions)

                summary = _build_import_summary(result, is_checking)
                confidence = "✅" if not result.get("errors") else "⚠️ 일부 항목이 불명확할 수 있어요. 확인해주세요."
                summary += f"<br>{confidence}"
                preview = _build_preview_table(transactions)

                return (
                    summary,
                    transactions,
                    preview,
                    gr.update(visible=True),
                    gr.update(visible=True),
                )

            # ── Save callback (shared) — reads JS bridge for edits ──
            def save_imported(bridge_json, transactions):
                """Save imported transactions with user edits from interactive table."""
                import json as _json
                import traceback as _tb
                try:
                    return _do_save_imported(bridge_json, transactions)
                except Exception as e:
                    _tb.print_exc()
                    return (
                        f"<p style='color:#e74c3c'>❌ Error: {type(e).__name__}: {e}</p>",
                        gr.update(visible=False),
                        [],
                        gr.update(visible=False),
                    )

            def _do_save_imported(bridge_json, transactions):
                import json as _json

                # Gradio 6 strips <script> tags from gr.HTML, so the JS bridge
                # may be empty. Fall back to saving from state directly.
                if not bridge_json or not bridge_json.strip() or bridge_json.strip() == '[]':
                    if transactions:
                        # Save all non-duplicate, non-excluded transactions from state
                        final_transactions = [
                            t for t in transactions
                            if not t.get("is_duplicate", False) and t.get("category") != "__exclude__"
                        ]
                        if not final_transactions:
                            dup_count = sum(1 for t in transactions if t.get("is_duplicate", False))
                            if dup_count > 0:
                                return (
                                    f"<p>🔁 {dup_count}건 중복 제외됨 — 새로 저장할 거래가 없어요.</p>",
                                    gr.update(visible=False), [], gr.update(visible=False),
                                )
                            return (
                                "<p style='color:#e74c3c'>저장할 거래가 없어요.</p>",
                                gr.update(visible=False), [], gr.update(visible=False),
                            )

                        result = save_imported_transactions(final_transactions)
                        dup_skipped = sum(1 for t in transactions if t.get("is_duplicate", False))

                        session = get_session()
                        try:
                            today = date.today()
                            spending = _get_month_spending(session, today.year, today.month)
                            config = _load_budget_targets()
                            budgets = config.get("monthly_budgets", {})
                        finally:
                            session.close()

                        cat_totals = {}
                        for txn in final_transactions:
                            cat = txn.get("category", "misc")
                            cat_totals[cat] = cat_totals.get(cat, 0) + txn["amount"]

                        warnings = []
                        for cat, total in sorted(cat_totals.items(), key=lambda x: x[1], reverse=True):
                            cat_name = CATEGORY_NAMES.get(cat, cat)
                            budget = budgets.get(cat, {}).get("target", 0)
                            month_total = spending.get(cat, 0)
                            pct = (month_total / budget * 100) if budget > 0 else (100 if month_total > 0 else 0)
                            icon = "✅"
                            if budget == 0 and month_total > 0:
                                icon = "🚨"
                            elif pct >= 100:
                                icon = "🚨 예산 초과!"
                            elif pct >= 80:
                                icon = "⚠️ 주의!"
                            warnings.append(f"{icon} {cat_name}: ${total:,.2f} (이번 달 합계: ${month_total:,.2f}/${budget})")

                        summary = result.replace(chr(10), "<br>")
                        if dup_skipped > 0:
                            summary += f"<br>🔁 {dup_skipped}건 중복 제외됨"
                        details = "<br>".join(warnings)

                        return (
                            f"<div style='padding:10px;background:#d4edda;border-radius:8px'>"
                            f"<p>{summary}</p>"
                            f"<hr><p><strong>카테고리별 현황:</strong></p>"
                            f"<p>{details}</p>"
                            f"</div>",
                            gr.update(visible=False), [], gr.update(visible=False),
                        )

                if not transactions:
                    return (
                        "<p style='color:#e74c3c'>저장할 거래가 없어요.</p>",
                        gr.update(visible=False),  # mapping_html
                        [],                         # mapping_state
                        gr.update(visible=False),   # mapping_prompt_row
                    )

                # Parse edits from JS bridge
                edits = []
                if bridge_json and bridge_json.strip():
                    try:
                        edits = _json.loads(bridge_json)
                    except _json.JSONDecodeError:
                        pass

                # Apply edits: update categories, filter excluded
                changed_mappings = []  # track stores where user changed category
                final_transactions = []

                for edit in edits:
                    idx = edit.get("idx", -1)
                    if idx < 0 or idx >= len(transactions):
                        continue
                    if not edit.get("included", True):
                        continue  # user unchecked this row
                    if edit.get("category") == "__exclude__":
                        continue  # user selected 제외

                    txn = dict(transactions[idx])  # copy
                    new_cat = edit.get("category", txn["category"])
                    old_cat = txn["category"]

                    if new_cat != old_cat:
                        txn["category"] = new_cat
                        # Track the change for mapping prompt
                        changed_mappings.append({
                            "store": txn["store"],
                            "keyword": _extract_keyword(txn["store"]),
                            "category": new_cat,
                            "category_name": CATEGORY_NAMES.get(new_cat, new_cat),
                        })

                    final_transactions.append(txn)

                # Count skipped duplicates
                dup_skipped = 0
                for edit in edits:
                    idx = edit.get("idx", -1)
                    if idx < 0 or idx >= len(transactions):
                        continue
                    if not edit.get("included", True) and transactions[idx].get("is_duplicate", False):
                        dup_skipped += 1

                if not final_transactions:
                    if dup_skipped > 0:
                        return (
                            f"<p>🔁 {dup_skipped}건 중복 제외됨 — 새로 저장할 거래가 없어요.</p>",
                            gr.update(visible=False),
                            [],
                            gr.update(visible=False),
                        )
                    return (
                        "<p style='color:#e74c3c'>저장할 거래가 없어요. (모두 제외됨)</p>",
                        gr.update(visible=False),
                        [],
                        gr.update(visible=False),
                    )

                # Save to database
                result = save_imported_transactions(final_transactions)

                # Build category summary with budget warnings
                session = get_session()
                try:
                    today = date.today()
                    spending = _get_month_spending(session, today.year, today.month)
                    config = _load_budget_targets()
                    budgets = config.get("monthly_budgets", {})
                finally:
                    session.close()

                cat_totals = {}
                for txn in final_transactions:
                    cat = txn.get("category", "misc")
                    cat_totals[cat] = cat_totals.get(cat, 0) + txn["amount"]

                warnings = []
                for cat, total in sorted(cat_totals.items(), key=lambda x: x[1], reverse=True):
                    cat_name = CATEGORY_NAMES.get(cat, cat)
                    budget = budgets.get(cat, {}).get("target", 0)
                    month_total = spending.get(cat, 0)
                    pct = (month_total / budget * 100) if budget > 0 else (100 if month_total > 0 else 0)

                    icon = "✅"
                    if budget == 0 and month_total > 0:
                        icon = "🚨"
                    elif pct >= 100:
                        icon = "🚨 예산 초과!"
                    elif pct >= 80:
                        icon = "⚠️ 주의!"

                    warnings.append(f"{icon} {cat_name}: ${total:,.2f} (이번 달 합계: ${month_total:,.2f}/${budget})")

                summary = result.replace(chr(10), "<br>")
                if dup_skipped > 0:
                    summary += f"<br>🔁 {dup_skipped}건 중복 제외됨"
                details = "<br>".join(warnings)

                save_html = (
                    f"<div style='padding:10px;background:#d4edda;border-radius:8px'>"
                    f"<p>{summary}</p>"
                    f"<hr><p><strong>카테고리별 현황:</strong></p>"
                    f"<p>{details}</p>"
                    f"</div>"
                )

                # Check for mapping prompt — deduplicate by keyword
                if changed_mappings:
                    seen_keywords = set()
                    unique_mappings = []
                    for m in changed_mappings:
                        kw = m["keyword"].lower()
                        if kw and kw not in seen_keywords:
                            seen_keywords.add(kw)
                            unique_mappings.append(m)

                    if unique_mappings:
                        mapping_items = "".join(
                            f"<li><strong>{m['store']}</strong> → <code>{m['keyword']}</code> → {m['category_name']}</li>"
                            for m in unique_mappings
                        )
                        mapping_html_content = (
                            f"<div style='padding:10px;background:#fff3cd;border-radius:8px;margin-top:10px'>"
                            f"<p><strong>🔄 이 가맹점을 항상 이 카테고리로 분류할까요?</strong></p>"
                            f"<ul style='margin:6px 0'>{mapping_items}</ul>"
                            f"</div>"
                        )
                        return (
                            save_html,
                            gr.update(value=mapping_html_content, visible=True),
                            unique_mappings,
                            gr.update(visible=True),
                        )

                return (
                    save_html,
                    gr.update(visible=False),
                    [],
                    gr.update(visible=False),
                )

            def _extract_keyword(store_name):
                """Extract a meaningful keyword from store name for merchant mapping."""
                if not store_name:
                    return ""
                # Remove common prefixes/suffixes, take first significant word
                name = store_name.strip()
                # Remove transaction-style prefixes like "DD *", "SQ *", etc.
                import re
                name = re.sub(r'^[A-Z]{2,4}\s*\*\s*', '', name)
                # Remove trailing numbers, location codes
                name = re.sub(r'\s+#?\d+.*$', '', name)
                name = re.sub(r'\s+[A-Z]{2}\s+\d{5}.*$', '', name)  # Remove city/state/zip suffixes
                return name.strip().lower()

            # ── Mapping callbacks ──
            def add_all_mappings(mappings):
                """Add all suggested merchant→category mappings."""
                if not mappings:
                    return (
                        gr.update(value="<p>추가할 매핑이 없어요.</p>", visible=True),
                        gr.update(visible=False),
                    )
                added = []
                for m in mappings:
                    kw = m["keyword"].lower().strip()
                    cat = m["category"]
                    if kw:
                        save_custom_merchant(kw, cat)
                        cat_name = CATEGORY_NAMES.get(cat, cat)
                        added.append(f"<code>{kw}</code> → {cat_name}")

                if added:
                    items = ", ".join(added)
                    return (
                        gr.update(
                            value=f"<div style='padding:8px;background:#d4edda;border-radius:6px'>✅ {len(added)}개 매핑 추가 완료: {items}</div>",
                            visible=True,
                        ),
                        gr.update(visible=False),
                    )
                return (
                    gr.update(value="<p>추가할 매핑이 없어요.</p>", visible=True),
                    gr.update(visible=False),
                )

            def skip_mappings():
                """Skip mapping suggestions."""
                return (
                    gr.update(value="<p style='color:#888'>매핑 추가를 건너뛰었어요.</p>", visible=True),
                    gr.update(visible=False),
                )

            # ── Cancel callback ──
            def cancel_import():
                return (
                    "",     # import_status
                    [],     # import_parsed_state
                    "",     # import_preview_html
                    gr.update(visible=False),   # import_save_btn
                    gr.update(visible=False),   # import_cancel_btn
                    "",     # import_save_result
                    gr.update(value="", visible=False),  # import_mapping_html
                    [],     # import_mapping_state
                    gr.update(visible=False),   # mapping_prompt_row
                )

            # ── Wire up CSV parse ──
            csv_parse_btn.click(
                fn=preview_csv,
                inputs=[csv_file, account_select],
                outputs=[import_status, import_parsed_state, import_preview_html, import_save_btn, import_cancel_btn],
            )

            # ── Wire up screenshot parse ──
            stmt_parse_btn.click(
                fn=parse_screenshots,
                inputs=[stmt_images, account_select],
                outputs=[import_status, import_parsed_state, import_preview_html, import_save_btn, import_cancel_btn],
            )

            # ── Wire up save with JS bridge ──
            # Save: bridge textbox is auto-synced by JS on every checkbox/dropdown change.
            # Python just reads the current value — no JS param needed.
            import_save_btn.click(
                fn=save_imported,
                inputs=[import_bridge, import_parsed_state],
                outputs=[import_save_result, import_mapping_html, import_mapping_state, mapping_prompt_row],
            )

            # ── Wire up mapping buttons ──
            mapping_add_btn.click(
                fn=add_all_mappings,
                inputs=[import_mapping_state],
                outputs=[import_mapping_html, mapping_prompt_row],
            )
            mapping_skip_btn.click(
                fn=skip_mappings,
                outputs=[import_mapping_html, mapping_prompt_row],
            )

            # ── Wire up cancel ──
            import_cancel_btn.click(
                fn=cancel_import,
                outputs=[
                    import_status, import_parsed_state, import_preview_html,
                    import_save_btn, import_cancel_btn, import_save_result,
                    import_mapping_html, import_mapping_state, mapping_prompt_row,
                ],
            )

        # ── Tab 5: Settings ────────────────────────────
        with gr.Tab("⚙️ Settings"):
            gr.Markdown("### 가맹점 → 카테고리 매핑 관리")

            # ── Section 1: Merchant Mapping Table ──
            with gr.Accordion("📋 가맹점 매핑 테이블", open=True):
                gr.Markdown(
                    "가맹점 키워드별 카테고리를 확인하고 수정할 수 있어요. "
                    "**커스텀**으로 표시된 항목은 직접 추가한 매핑이에요."
                )
                merchant_table_html = gr.HTML(value="")

                with gr.Row():
                    settings_refresh_btn = gr.Button("🔄 새로고침", size="sm")

                # Edit existing mapping
                gr.Markdown("#### ✏️ 매핑 수정")
                with gr.Row():
                    edit_keyword = gr.Textbox(
                        label="키워드",
                        placeholder="수정할 키워드 입력 (예: doordash)",
                        scale=2,
                    )
                    edit_category = gr.Dropdown(
                        choices=CATEGORY_CHOICES_GROUPED,
                        label="새 카테고리",
                        scale=2,
                    )
                    edit_save_btn = gr.Button("💾 저장", variant="primary", size="sm", scale=1)
                edit_result = gr.HTML(value="")

                # Add new mapping
                gr.Markdown("#### ➕ 새 매핑 추가")
                with gr.Row():
                    new_keyword = gr.Textbox(
                        label="키워드",
                        placeholder="새 키워드 (예: chick-fil-a)",
                        scale=2,
                    )
                    new_category = gr.Dropdown(
                        choices=CATEGORY_CHOICES_GROUPED,
                        label="카테고리",
                        scale=2,
                    )
                    new_add_btn = gr.Button("➕ 추가", variant="primary", size="sm", scale=1)
                add_result = gr.HTML(value="")

                # Delete mapping
                gr.Markdown("#### 🗑️ 커스텀 매핑 삭제")
                gr.Markdown("_기본 매핑은 삭제할 수 없어요. 커스텀 매핑만 삭제 가능합니다._")
                with gr.Row():
                    del_keyword = gr.Textbox(
                        label="삭제할 키워드",
                        placeholder="커스텀 키워드 입력",
                        scale=3,
                    )
                    del_btn = gr.Button("🗑️ 삭제", variant="stop", size="sm", scale=1)
                del_result = gr.HTML(value="")

            # ── Section 2: Uncategorized Transactions ──
            with gr.Accordion("❓ 미분류 거래 (misc)", open=True):
                gr.Markdown(
                    "자동 분류가 안 된 거래들이에요 (기타 카테고리). "
                    "올바른 카테고리를 지정하고, 원하면 자동 매핑에도 추가할 수 있어요."
                )
                uncat_refresh_btn = gr.Button("🔄 미분류 거래 불러오기", size="sm")
                uncat_html = gr.HTML(value="")
                uncat_state = gr.State(value=[])

                gr.Markdown("#### 거래 카테고리 변경")
                with gr.Row():
                    fix_txn_id = gr.Number(label="거래 ID", precision=0, scale=1)
                    fix_category = gr.Dropdown(
                        choices=CATEGORY_CHOICES_GROUPED,
                        label="새 카테고리",
                        scale=2,
                    )
                    fix_save_btn = gr.Button("💾 변경", variant="primary", size="sm", scale=1)
                fix_result = gr.HTML(value="")

                gr.Markdown("#### 자동 매핑 추가 (이 가맹점을 항상 이 카테고리로)")
                with gr.Row():
                    auto_keyword = gr.Textbox(
                        label="키워드",
                        placeholder="가맹점 이름의 키워드 (예: wayne's pest)",
                        scale=2,
                    )
                    auto_category = gr.Dropdown(
                        choices=CATEGORY_CHOICES_GROUPED,
                        label="카테고리",
                        scale=2,
                    )
                    auto_add_btn = gr.Button("➕ 매핑 추가 + 거래 일괄 변경", variant="primary", size="sm", scale=2)
                auto_result = gr.HTML(value="")

            # ── Section 3: Auto-Export ──
            with gr.Accordion("📥 자동 리포트 내보내기", open=False):
                gr.Markdown(
                    "매달 1일에 전월 리포트를 자동 생성합니다.\n"
                    "파일은 `data/reports/` 폴더에 저장돼요."
                )

                import json as _settings_json
                _settings_path = os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), "data", "settings.json"
                )

                def _load_settings():
                    if os.path.exists(_settings_path):
                        try:
                            with open(_settings_path, "r") as f:
                                return _settings_json.load(f)
                        except Exception:
                            return {}
                    return {}

                def _save_settings(settings):
                    os.makedirs(os.path.dirname(_settings_path), exist_ok=True)
                    with open(_settings_path, "w") as f:
                        _settings_json.dump(settings, f, indent=2)

                current_settings = _load_settings()
                auto_export_enabled = current_settings.get("auto_export_monthly", False)

                auto_export_chk = gr.Checkbox(
                    label="매달 1일에 전월 리포트 자동 생성",
                    value=auto_export_enabled,
                    info="지출내역 + 예산현황 Excel 파일을 data/reports/ 에 저장합니다",
                )
                auto_export_result = gr.HTML(value="")

                # Manual export for any month
                gr.Markdown("#### 수동 리포트 생성")
                with gr.Row():
                    export_year = gr.Number(
                        label="년도", value=date.today().year, precision=0, scale=1,
                    )
                    export_month = gr.Number(
                        label="월", value=date.today().month, precision=0,
                        minimum=1, maximum=12, scale=1,
                    )
                    manual_export_btn = gr.Button(
                        "📥 리포트 생성", variant="primary", size="sm", scale=2,
                    )
                manual_export_result = gr.HTML(value="")
                manual_export_file = gr.File(label="다운로드", visible=False)

                def toggle_auto_export(enabled):
                    settings = _load_settings()
                    settings["auto_export_monthly"] = enabled
                    _save_settings(settings)
                    if enabled:
                        return "<p style='color:#27ae60'>✅ 자동 리포트 활성화! 매달 1일에 전월 리포트가 생성됩니다.</p>"
                    else:
                        return "<p style='color:#888'>자동 리포트 비활성화.</p>"

                def manual_export(yr, mo):
                    try:
                        yr = int(yr)
                        mo = int(mo)
                        if mo < 1 or mo > 12:
                            return "월은 1~12 사이로 입력해주세요.", gr.update(visible=False)
                        fp1 = export_monthly_transactions(yr, mo)
                        fp2 = export_budget_overview(yr, mo)
                        fn1 = os.path.basename(fp1)
                        fn2 = os.path.basename(fp2)
                        return (
                            f"<div style='padding:8px;background:#d4edda;border-radius:6px'>"
                            f"✅ 생성 완료!<br>"
                            f"• <strong>{fn1}</strong><br>"
                            f"• <strong>{fn2}</strong><br>"
                            f"위치: data/reports/</div>",
                            gr.update(value=fp2, visible=True),
                        )
                    except Exception as e:
                        return (
                            f"<div style='padding:8px;background:#f8d7da;border-radius:6px'>❌ 오류: {e}</div>",
                            gr.update(visible=False),
                        )

                auto_export_chk.change(
                    fn=toggle_auto_export,
                    inputs=[auto_export_chk],
                    outputs=[auto_export_result],
                )
                manual_export_btn.click(
                    fn=manual_export,
                    inputs=[export_year, export_month],
                    outputs=[manual_export_result, manual_export_file],
                )

            # ── Section 4: Data Reset ──
            with gr.Accordion("🗑️ 데이터 초기화", open=False):
                gr.Markdown(
                    "⚠️ 지출 기록을 삭제합니다. 냉장고 재고와 식단은 영향 없어요.\n\n"
                    "**주의: 삭제된 데이터는 복구할 수 없습니다.**"
                )

                # ── Reset ALL transactions ──
                gr.Markdown("#### 전체 초기화")
                reset_all_btn = gr.Button(
                    "🗑️ 지출 기록 초기화 (전체)", variant="stop", size="sm"
                )
                with gr.Row(visible=False) as reset_all_confirm_row:
                    gr.Markdown(
                        "**⚠️ 정말 모든 지출 기록을 삭제할까요? 이 작업은 되돌릴 수 없어요.**"
                    )
                with gr.Row(visible=False) as reset_all_buttons_row:
                    reset_all_yes = gr.Button("✅ 네, 전부 삭제합니다", variant="stop", size="sm", scale=1)
                    reset_all_no = gr.Button("❌ 취소", variant="secondary", size="sm", scale=1)
                reset_all_result = gr.HTML(value="")

                # ── Reset THIS MONTH only ──
                gr.Markdown("#### 이번 달만 초기화")
                reset_month_btn = gr.Button(
                    "🗑️ 이번 달만 초기화", variant="stop", size="sm"
                )
                with gr.Row(visible=False) as reset_month_confirm_row:
                    gr.Markdown(
                        "**⚠️ 이번 달 지출 기록만 삭제할까요? 이 작업은 되돌릴 수 없어요.**"
                    )
                with gr.Row(visible=False) as reset_month_buttons_row:
                    reset_month_yes = gr.Button("✅ 네, 이번 달만 삭제합니다", variant="stop", size="sm", scale=1)
                    reset_month_no = gr.Button("❌ 취소", variant="secondary", size="sm", scale=1)
                reset_month_result = gr.HTML(value="")

            # ── Settings callback functions ──

            def build_merchant_table():
                """Build HTML table of all merchant mappings."""
                all_merchants = get_all_merchants()
                customs = _load_custom_merchants()

                rows = []
                for keyword in sorted(all_merchants.keys()):
                    category = all_merchants[keyword]
                    cat_name = CATEGORY_NAMES.get(category, category)
                    is_custom = keyword in customs

                    badge = ""
                    row_style = ""
                    if is_custom:
                        badge = " <span style='background:#007bff;color:white;padding:1px 6px;border-radius:10px;font-size:11px'>커스텀</span>"
                        row_style = "background:#e8f4fd;"

                    rows.append(
                        f"<tr style='{row_style}'>"
                        f"<td><code>{keyword}</code>{badge}</td>"
                        f"<td>{cat_name}</td>"
                        f"</tr>"
                    )

                html = (
                    f"<p><strong>총 {len(all_merchants)}개 매핑</strong> "
                    f"(기본 {len(MERCHANT_CATEGORIES)}개 + 커스텀 {len(customs)}개)</p>"
                    "<table style='width:100%;border-collapse:collapse;font-size:13px'>"
                    "<thead><tr style='border-bottom:2px solid #333'>"
                    "<th style='text-align:left'>키워드</th>"
                    "<th style='text-align:left'>카테고리</th>"
                    "</tr></thead><tbody>"
                )
                html += "".join(rows)
                html += "</tbody></table>"
                return html

            def edit_merchant_mapping(keyword, category):
                """Edit an existing merchant mapping (saves as custom override)."""
                if not keyword or not keyword.strip():
                    return build_merchant_table(), "<p style='color:#e74c3c'>키워드를 입력해주세요.</p>"
                if not category:
                    return build_merchant_table(), "<p style='color:#e74c3c'>카테고리를 선택해주세요.</p>"

                keyword = keyword.strip().lower()
                cat_name = CATEGORY_NAMES.get(category, category)
                save_custom_merchant(keyword, category)

                was_default = keyword in MERCHANT_CATEGORIES
                note = " (기본 매핑을 커스텀으로 오버라이드)" if was_default else ""

                return (
                    build_merchant_table(),
                    f"<p style='color:#27ae60'>✅ <code>{keyword}</code> → {cat_name} 저장!{note}</p>",
                )

            def add_merchant_mapping(keyword, category):
                """Add a new merchant mapping."""
                if not keyword or not keyword.strip():
                    return build_merchant_table(), "<p style='color:#e74c3c'>키워드를 입력해주세요.</p>"
                if not category:
                    return build_merchant_table(), "<p style='color:#e74c3c'>카테고리를 선택해주세요.</p>"

                keyword = keyword.strip().lower()
                cat_name = CATEGORY_NAMES.get(category, category)

                all_merchants = get_all_merchants()
                if keyword in all_merchants:
                    existing_cat = CATEGORY_NAMES.get(all_merchants[keyword], all_merchants[keyword])
                    return (
                        build_merchant_table(),
                        f"<p style='color:#e67e22'>⚠️ <code>{keyword}</code>는 이미 {existing_cat}(으)로 매핑되어 있어요. "
                        f"변경하려면 '매핑 수정'을 이용해주세요.</p>",
                    )

                save_custom_merchant(keyword, category)
                return (
                    build_merchant_table(),
                    f"<p style='color:#27ae60'>✅ <code>{keyword}</code> → {cat_name} 추가 완료!</p>",
                )

            def delete_merchant_mapping(keyword):
                """Delete a custom merchant mapping."""
                if not keyword or not keyword.strip():
                    return build_merchant_table(), "<p style='color:#e74c3c'>키워드를 입력해주세요.</p>"

                keyword = keyword.strip().lower()
                if not is_custom_merchant(keyword):
                    if keyword in MERCHANT_CATEGORIES:
                        return (
                            build_merchant_table(),
                            f"<p style='color:#e67e22'>⚠️ <code>{keyword}</code>는 기본 매핑이라 삭제할 수 없어요.</p>",
                        )
                    return (
                        build_merchant_table(),
                        f"<p style='color:#e74c3c'>❌ <code>{keyword}</code> 매핑을 찾을 수 없어요.</p>",
                    )

                delete_custom_merchant(keyword)
                return (
                    build_merchant_table(),
                    f"<p style='color:#27ae60'>✅ <code>{keyword}</code> 커스텀 매핑 삭제 완료!</p>",
                )

            def load_uncategorized():
                """Load recent transactions tagged as misc (fallback category)."""
                session = get_session()
                try:
                    from sqlalchemy import desc
                    txns = (
                        session.query(Transaction)
                        .filter(Transaction.category == "misc")
                        .order_by(desc(Transaction.date), desc(Transaction.id))
                        .limit(50)
                        .all()
                    )

                    if not txns:
                        return "<p>미분류(기타) 거래가 없어요! 🎉</p>", []

                    rows = []
                    txn_list = []
                    for t in txns:
                        rows.append(
                            f"<tr>"
                            f"<td style='font-weight:bold'>{t.id}</td>"
                            f"<td>{t.date}</td>"
                            f"<td>{t.store}</td>"
                            f"<td style='text-align:right'>${t.amount:.2f}</td>"
                            f"<td>{t.card or '—'}</td>"
                            f"<td>{t.description or '—'}</td>"
                            f"</tr>"
                        )
                        txn_list.append({
                            "id": t.id,
                            "store": t.store,
                            "amount": t.amount,
                            "date": str(t.date),
                        })

                    html = (
                        f"<p><strong>{len(txns)}건의 미분류 거래</strong></p>"
                        "<table style='width:100%;border-collapse:collapse;font-size:13px'>"
                        "<thead><tr style='border-bottom:2px solid #333'>"
                        "<th>ID</th>"
                        "<th>날짜</th>"
                        "<th>가맹점</th>"
                        "<th style='text-align:right'>금액</th>"
                        "<th>카드</th>"
                        "<th>메모</th>"
                        "</tr></thead><tbody>"
                    )
                    html += "".join(rows)
                    html += "</tbody></table>"
                    html += "<p><em>위 표의 ID를 사용해서 카테고리를 변경할 수 있어요.</em></p>"

                    return html, txn_list
                finally:
                    session.close()

            def fix_transaction_category(txn_id, new_category):
                """Update a single transaction's category."""
                if not txn_id or txn_id <= 0:
                    return "<p style='color:#e74c3c'>거래 ID를 입력해주세요.</p>"
                if not new_category:
                    return "<p style='color:#e74c3c'>카테고리를 선택해주세요.</p>"

                session = get_session()
                try:
                    txn = session.query(Transaction).filter(Transaction.id == int(txn_id)).first()
                    if not txn:
                        return f"<p style='color:#e74c3c'>ID {int(txn_id)} 거래를 찾을 수 없어요.</p>"

                    old_cat = CATEGORY_NAMES.get(txn.category, txn.category)
                    new_cat_name = CATEGORY_NAMES.get(new_category, new_category)
                    txn.category = new_category
                    session.commit()

                    return (
                        f"<p style='color:#27ae60'>✅ [{txn.store}] {old_cat} → {new_cat_name} 변경 완료! "
                        f"(ID: {int(txn_id)})</p>"
                        f"<p><em>💡 이 가맹점을 항상 이 카테고리로 분류하려면 아래 '자동 매핑 추가'를 이용해주세요.</em></p>"
                    )
                finally:
                    session.close()

            def auto_add_mapping_and_fix(keyword, category):
                """Add merchant mapping AND re-categorize all matching misc (uncategorized) transactions."""
                if not keyword or not keyword.strip():
                    return "<p style='color:#e74c3c'>키워드를 입력해주세요.</p>"
                if not category:
                    return "<p style='color:#e74c3c'>카테고리를 선택해주세요.</p>"

                keyword = keyword.strip().lower()
                cat_name = CATEGORY_NAMES.get(category, category)

                # Save to custom merchants
                save_custom_merchant(keyword, category)

                # Update all matching misc (uncategorized) transactions
                session = get_session()
                try:
                    from sqlalchemy import func
                    txns = (
                        session.query(Transaction)
                        .filter(Transaction.category == "misc")
                        .filter(func.lower(Transaction.store).contains(keyword))
                        .all()
                    )

                    count = len(txns)
                    for txn in txns:
                        txn.category = category
                    session.commit()

                    return (
                        f"<p style='color:#27ae60'>"
                        f"✅ 매핑 추가: <code>{keyword}</code> → {cat_name}<br>"
                        f"✅ {count}건의 기존 거래 카테고리 일괄 변경 완료!"
                        f"</p>"
                    )
                finally:
                    session.close()

            # ── Reset callback functions ──

            def show_reset_all_confirm():
                """Show confirmation prompt for full reset."""
                return gr.update(visible=True), gr.update(visible=True), ""

            def hide_reset_all_confirm():
                """Hide confirmation prompt for full reset."""
                return gr.update(visible=False), gr.update(visible=False), "<p style='color:#7f8c8d'>취소되었어요.</p>"

            def execute_reset_all():
                """Delete ALL transactions from the database."""
                session = get_session()
                try:
                    count = session.query(Transaction).count()
                    if count == 0:
                        return (
                            gr.update(visible=False),
                            gr.update(visible=False),
                            "<p style='color:#e67e22'>삭제할 지출 기록이 없어요.</p>",
                        )
                    session.query(Transaction).delete()
                    session.commit()
                    return (
                        gr.update(visible=False),
                        gr.update(visible=False),
                        f"<p style='color:#27ae60'>✅ 전체 지출 기록 {count}건이 삭제되었어요.</p>",
                    )
                except Exception as e:
                    session.rollback()
                    return (
                        gr.update(visible=False),
                        gr.update(visible=False),
                        f"<p style='color:#e74c3c'>❌ 오류: {e}</p>",
                    )
                finally:
                    session.close()

            def show_reset_month_confirm():
                """Show confirmation prompt for current month reset."""
                return gr.update(visible=True), gr.update(visible=True), ""

            def hide_reset_month_confirm():
                """Hide confirmation prompt for current month reset."""
                return gr.update(visible=False), gr.update(visible=False), "<p style='color:#7f8c8d'>취소되었어요.</p>"

            def execute_reset_month():
                """Delete only this month's transactions."""
                session = get_session()
                try:
                    today = date.today()
                    month_start = today.replace(day=1)
                    count = (
                        session.query(Transaction)
                        .filter(Transaction.date >= month_start)
                        .count()
                    )
                    if count == 0:
                        month_label = today.strftime("%Y년 %m월")
                        return (
                            gr.update(visible=False),
                            gr.update(visible=False),
                            f"<p style='color:#e67e22'>{month_label}에 삭제할 지출 기록이 없어요.</p>",
                        )
                    session.query(Transaction).filter(
                        Transaction.date >= month_start
                    ).delete(synchronize_session="fetch")
                    session.commit()
                    month_label = today.strftime("%Y년 %m월")
                    return (
                        gr.update(visible=False),
                        gr.update(visible=False),
                        f"<p style='color:#27ae60'>✅ {month_label} 지출 기록 {count}건이 삭제되었어요.</p>",
                    )
                except Exception as e:
                    session.rollback()
                    return (
                        gr.update(visible=False),
                        gr.update(visible=False),
                        f"<p style='color:#e74c3c'>❌ 오류: {e}</p>",
                    )
                finally:
                    session.close()

            # ── Wire up Settings events ──

            # Merchant table refresh
            settings_refresh_btn.click(fn=build_merchant_table, outputs=[merchant_table_html])

            # Load table on tab open (initial)
            demo.load(fn=build_merchant_table, outputs=[merchant_table_html])

            # Edit mapping
            edit_save_btn.click(
                fn=edit_merchant_mapping,
                inputs=[edit_keyword, edit_category],
                outputs=[merchant_table_html, edit_result],
            )

            # Add mapping
            new_add_btn.click(
                fn=add_merchant_mapping,
                inputs=[new_keyword, new_category],
                outputs=[merchant_table_html, add_result],
            )

            # Delete mapping
            del_btn.click(
                fn=delete_merchant_mapping,
                inputs=[del_keyword],
                outputs=[merchant_table_html, del_result],
            )

            # Uncategorized transactions
            uncat_refresh_btn.click(
                fn=load_uncategorized,
                outputs=[uncat_html, uncat_state],
            )

            # Fix single transaction
            fix_save_btn.click(
                fn=fix_transaction_category,
                inputs=[fix_txn_id, fix_category],
                outputs=[fix_result],
            )

            # Auto-add mapping + bulk fix
            auto_add_btn.click(
                fn=auto_add_mapping_and_fix,
                inputs=[auto_keyword, auto_category],
                outputs=[auto_result],
            )

            # ── Reset: ALL transactions ──
            reset_all_btn.click(
                fn=show_reset_all_confirm,
                outputs=[reset_all_confirm_row, reset_all_buttons_row, reset_all_result],
            )
            reset_all_no.click(
                fn=hide_reset_all_confirm,
                outputs=[reset_all_confirm_row, reset_all_buttons_row, reset_all_result],
            )
            reset_all_yes.click(
                fn=execute_reset_all,
                outputs=[reset_all_confirm_row, reset_all_buttons_row, reset_all_result],
            )

            # ── Reset: This month only ──
            reset_month_btn.click(
                fn=show_reset_month_confirm,
                outputs=[reset_month_confirm_row, reset_month_buttons_row, reset_month_result],
            )
            reset_month_no.click(
                fn=hide_reset_month_confirm,
                outputs=[reset_month_confirm_row, reset_month_buttons_row, reset_month_result],
            )
            reset_month_yes.click(
                fn=execute_reset_month,
                outputs=[reset_month_confirm_row, reset_month_buttons_row, reset_month_result],
            )


if __name__ == "__main__":
    demo.launch(server_name="0.0.0.0", share=False, server_port=7871)
