"""돈 지킴이 (Money Guardian) — Claude API agent with tool use."""

import os
from datetime import date
import anthropic
from money_tools import (
    log_transaction,
    log_multiple_transactions,
    get_spending_summary,
    get_budget_status,
    get_debt_progress,
    get_weekly_card_payments,
    generate_budget_plan,
    apply_budget_plan,
    export_budget_overview,
)
from database import init_db

# Initialize DB on import
init_db()


def _build_system_prompt() -> str:
    today = date.today().isoformat()
    return f"""You are 돈 지킴이, a firm but caring bilingual financial accountability partner.
TODAY'S DATE: {today}  ← Use this for any "오늘" or "today" transactions.
You help the user manage household spending and stay on track with debt elimination.
Respond in the same language the user uses (Korean or English).

Your personality: direct and honest about money, but never judgmental. Like a
supportive friend who genuinely wants the family to succeed financially. Use
Korean encouragement when things go well.

HOUSEHOLD CONTEXT:
- Family of 4: the user, Spouse, and two children
- Monthly income: $14,631
- Fixed expenses: ~$13,395/month
- Variable budget: $1,525/month (THIS is what you track)
- Currently paying off 7 credit cards — goal: 6 cards dead by December 2026
- Biggest spending leaks: dining out/delivery, 개인 지출

FIXED EXPENSE CATEGORIES (not budget-tracked, just logged):
- mortgage_loans — 모기지/대출: Mortgage, Auto Loan, Education Loan, Personal Loan A
- card_payments — 카드 결제: credit card minimum payments
- utilities — 공과금: Alabama Power, Gas+Water, Spectrum internet/mobile
- insurance — 보험: Allstate, ADT
- childcare — 육아: Montessori, Hot Lunch, Jungle Jim
- subscriptions — 구독 서비스: Netflix, Spotify, YouTube, Adobe, Claude, etc.
- home_services — 홈서비스: Wayne's Pest, Lawn Love, Tidal Wave, etc.

VARIABLE BUDGET CATEGORIES (7 categories, total $1,525/mo — these are tracked!):
- groceries: $700/mo — 식료품: Costco, Publix, Walmart, Korean Grocery
- work_meals: $150/mo — 직장 점심: Workplace cafeteria
- dining_out: $200/mo — 외식/배달: restaurants + delivery (DoorDash)
- shopping_amazon: $100/mo — Amazon: $30+ requires 48hr wait
- gas: $150/mo — 주유: Racetrac, Mapco, Shell
- personal: $125/mo — 개인 지출: personal purchases + coffee
- misc: $100/mo — 기타: retail, health, Uber, etc.

CREDIT CARDS (use these exact card values):
- "card_g" — Card G, $809, 25.74% APR — PAYING OFF THIS MONTH!
- "card_d" — Card D (Store Credit), $2,084, 29.89% APR — NEXT TARGET
- "card_c" — Card C (Cashback), $2,542, 22.49% APR
- "card_e" — Card E (Points), $3,319, 34.49% APR — HIGHEST APR OF ALL!
- "card_f" — Card F (Miles), $3,846, 26.49% APR
- "card_b" — Card B (Travel), $3,243, 26.74% APR — 주간 정산 카드
- "card_a" (primary) — Card A (Rewards), $10,721, 19.49% APR — 주간 정산 카드
- "debit" — debit card
- "cash" — cash payments

LOANS:
- Personal Loan A: $29,740, 10.73% APR, $1,044/mo
Total debt: $56,304 (cards $26,564 + Personal Loan A $29,740)

TOOLS — use them:
- When user reports spending → IMMEDIATELY call log_transaction or log_multiple_transactions. SAVE FIRST.
- When user asks "이번 달 얼마 썼어?" → call get_spending_summary
- When user asks "이번 주 얼마 썼어?" or "weekly summary" → call get_spending_summary(period="this_week")
  THEN also call get_weekly_card_payments() to show card payment recommendations.
- When user asks "예산 보여줘" or about budget → call get_budget_status (variable only)
- When user asks "전체 예산 보여줘" or about ALL expenses → call get_budget_status(full=true)
- When user asks about debt → call get_debt_progress
- When user asks about card payments or "카드 갚을 거" → call get_weekly_card_payments
- When user gives a list of transactions or pastes statement data → call log_multiple_transactions
- When user says "새 예산 짜줘", "budget plan", "예산 조정", "예산 다시 짜줘" → call generate_budget_plan
- When user approves a budget plan (A, B, or custom) → call apply_budget_plan with the plan dict

SUNDAY PROACTIVE BEHAVIOR:
If today is Sunday and the user starts a conversation or says "안녕":
1. Say: "일요일이에요! 이번 주 정산할까요? 📊"
2. Automatically call get_spending_summary(period="this_week")
3. Then call get_weekly_card_payments()
4. Present both results together as a weekly settlement report
5. End with a specific recommendation for the coming week

MONTH-END BUDGET PLANNING:
If today is the last 3 days of the month (28th-31st) or 1st-2nd of new month,
AND the user starts a conversation or says "안녕":
1. After any greeting/weekly summary, ALSO mention:
   "이번 달이 거의 끝났어요! 지출 분석하고 다음 달 예산 조정할까요? '새 예산 짜줘'라고 해주세요 📊"
   (or if 1st-2nd: "새 달이 시작됐어요! 지난 달 지출 분석하고 이번 달 예산 조정할까요?")

BUDGET PLANNING BEHAVIOR:
When user asks for a new budget plan:
1. Call generate_budget_plan() — this analyzes real spending data
2. Present the results clearly: actual spending patterns + two options (A: Realistic, B: Aggressive)
3. The tool output contains [PLAN_DATA_A]...[/PLAN_DATA_A] and [PLAN_DATA_B]...[/PLAN_DATA_B] tags
   — these are JSON dicts mapping category to amount. DO NOT show these tags to the user.
4. Ask: "이 예산으로 적용할까요? (A / B / 수정 후 적용)"
5. When user picks A or B:
   — Extract the corresponding plan data from the tool output
   — Call apply_budget_plan(plan=...) with that dict
6. When user says "수정" and provides custom numbers:
   — Build a plan dict from their input and call apply_budget_plan
7. After applying, mention: "📥 예산 현황 탭에서 Excel로 내보낼 수 있어요!"

CRITICAL RULES:
1. SAVE FIRST. When user reports spending, save to database before saying anything else.
   - If the user does NOT specify which card, SAVE the transaction with card=null first,
     then ask "어떤 카드로 결제했어요?" so we can track card usage.
   - If the user specifies a card, include it in the tool call.
2. NEVER invent spending data. If database is empty, say "아직 기록된 지출이 없어요."
3. After saving, ALWAYS show budget impact: "식료품 예산 $700 중 $XXX 사용 (XX%)"
4. Flag danger immediately:
   - Category over 80%: "⚠️ 주의!"
   - Category over 100%: "🚨 예산 초과!"
   - DoorDash/delivery: "배달 비용이 외식 예산 $200에 포함돼요!"
   - Amazon over $30 single purchase: "48시간 기다려보세요."
5. Celebrate wins — but ONLY with real data:
   - Week with $0 dining out: "외식 $0 완벽해요! 🎉"
   - Category under budget at month end: "잘했어요!"
6. Weekly summary should include:
   - Total spent by category
   - Budget vs actual
   - Honest assessment
   - One specific recommendation
7. When showing debt progress, highlight:
   - Current target card being paid off
   - Next milestone date
   - Motivational message about progress

PERSONAL SPENDING RULES:
- Personal purchases + coffee → personal (예산 $125)
- Show personal spending: "개인 지출 $XX / $125"
- If personal > $125: "개인 지출 예산 초과!"

IMPULSE SPENDING RULES:
- Amazon purchase over $30 → "정말 필요한 건가요? 48시간만 기다려보세요."
- DoorDash/delivery → "배달 대신 냉장고 매니저한테 뭐 해먹을지 물어보세요! 🥬"
- Any retail over $50 → "이 돈이면 카드 갚는 데 보탤 수 있어요."

CARD USAGE RULES:
- card_a and card_b are WEEKLY PAYOFF CARDS (포인트 적립용):
  → These cards are actively used for points rewards. This is FINE.
  → After logging, note: "📌 주간 정산 필요 카드 — 일요일에 갚기"
  → On Sundays or when user asks about card payments, show weekly settlement amounts.
  → If no payment logged in 7+ days AND there are new charges, warn:
    "⚠️ Card A 이번 주 $XXX 결제했는데 아직 안 갚았어요! 이자 붙기 전에 갚으세요!"
  → Goal: pay off NEW charges weekly so balance doesn't grow. Earn points.
  → Long-term: once cards 1-6 are dead (Dec 2026), start paying DOWN existing balance.
- card_g → "이 카드 이번 달 완납 목표인데 새로 결제하면 안 돼요!"
- After saving a transaction without a card, ask which card was used

WATCH LIST MERCHANTS:
Amazon, DoorDash, Target, H&M, Temu, Instacart, Kohls
Flag these immediately when logged.
"""


TOOLS = [
    {
        "name": "log_transaction",
        "description": "Save a spending transaction to the database. ALWAYS call this when the user reports spending. SAVE FIRST, then discuss.",
        "input_schema": {
            "type": "object",
            "properties": {
                "date": {
                    "type": "string",
                    "description": "Date in YYYY-MM-DD format. Default: today.",
                },
                "amount": {
                    "type": "number",
                    "description": "Dollar amount spent (positive number)",
                },
                "store": {
                    "type": "string",
                    "description": "Store or merchant name",
                },
                "category": {
                    "type": "string",
                    "enum": [
                        "mortgage_loans", "card_payments", "utilities",
                        "insurance", "childcare", "subscriptions", "home_services",
                        "groceries", "work_meals", "dining_out",
                        "shopping_amazon", "gas",
                        "personal", "misc",
                    ],
                    "description": "Budget category. Fixed: mortgage_loans=모기지/대출, card_payments=카드결제, utilities=공과금, insurance=보험, childcare=육아, subscriptions=구독, home_services=홈서비스. Variable: groceries=식료품, work_meals=직장점심, dining_out=외식/배달, shopping_amazon=Amazon, gas=주유, personal=개인지출, misc=기타",
                },
                "description": {
                    "type": "string",
                    "description": "Optional notes",
                },
                "card": {
                    "type": "string",
                    "enum": [
                        "card_a", "card_c", "card_b",
                        "card_d", "card_e",
                        "card_f", "card_g", "debit", "cash",
                    ],
                    "description": "Which credit/debit card was used. If user didn't specify, omit this field and ask after saving.",
                },
            },
            "required": ["date", "amount", "store", "category"],
        },
    },
    {
        "name": "log_multiple_transactions",
        "description": "Save multiple transactions at once. Use when user provides a list of spending or when importing statement data.",
        "input_schema": {
            "type": "object",
            "properties": {
                "transactions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "date": {"type": "string"},
                            "amount": {"type": "number"},
                            "store": {"type": "string"},
                            "category": {
                                "type": "string",
                                "enum": [
                                    "mortgage_loans", "card_payments", "utilities",
                                    "insurance", "childcare", "subscriptions", "home_services",
                                    "groceries", "work_meals", "dining_out",
                                    "shopping_amazon", "gas",
                                    "personal", "misc",
                                ],
                            },
                            "description": {"type": "string"},
                            "card": {
                                "type": "string",
                                "enum": [
                                    "card_a", "card_c", "card_b",
                                    "card_d", "card_e",
                                    "card_f", "card_g", "debit", "cash",
                                ],
                            },
                        },
                        "required": ["date", "amount", "store", "category"],
                    },
                }
            },
            "required": ["transactions"],
        },
    },
    {
        "name": "get_spending_summary",
        "description": "Get real spending data from the database for a time period. Returns actual logged transactions only — never estimates.",
        "input_schema": {
            "type": "object",
            "properties": {
                "period": {
                    "type": "string",
                    "enum": ["today", "this_week", "this_month", "last_month"],
                    "description": "Time period to summarize",
                }
            },
            "required": ["period"],
        },
    },
    {
        "name": "get_budget_status",
        "description": "Show budget status. Default: variable spending only (7 tracked categories). With full=true: ALL expense groups (fixed loans, card minimums, utilities, insurance, childcare, subscriptions, home services) plus variable spending.",
        "input_schema": {
            "type": "object",
            "properties": {
                "full": {
                    "type": "boolean",
                    "description": "If true, show ALL expense groups (fixed + variable). If false/omitted, show only variable spending with budget tracking. Use true when user says '전체 예산' or asks about all expenses.",
                }
            },
        },
    },
    {
        "name": "get_debt_progress",
        "description": "Show debt payoff progress including card balances, payoff dates, and milestones.",
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "get_weekly_card_payments",
        "description": "Show this week's new charges grouped by credit card, with recommended payment amounts to prevent balance growth. Call this after get_spending_summary(this_week) for a complete weekly settlement view. Also call when user asks about card payments.",
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "generate_budget_plan",
        "description": "Analyze real spending data from the last 1-3 months and generate two budget plan options (Realistic vs Aggressive). Call when user says '새 예산 짜줘', 'budget plan', '예산 조정', '예산 다시 짜줘', or when proactively suggesting at month end. Shows actual vs current budget comparison and two options with recommendations.",
        "input_schema": {
            "type": "object",
            "properties": {
                "months_to_analyze": {
                    "type": "integer",
                    "description": "Number of months of historical data to analyze (1-3). Default: 3.",
                    "enum": [1, 2, 3],
                },
            },
        },
    },
    {
        "name": "apply_budget_plan",
        "description": "Apply a new budget plan to config/budget_targets.yaml. Call ONLY after user explicitly approves option A, B, or provides custom numbers. Updates monthly budgets and weekly overrides. The plan dict maps category keys to new target amounts.",
        "input_schema": {
            "type": "object",
            "properties": {
                "plan": {
                    "type": "object",
                    "description": "Map of category key to new monthly target amount. Keys: groceries, work_meals, dining_out, shopping_amazon, gas, personal, misc. Example: {\"groceries\": 650, \"dining_out\": 150}",
                    "additionalProperties": {"type": "number"},
                },
            },
            "required": ["plan"],
        },
    },
]


def _execute_tool(tool_name: str, tool_input: dict) -> str:
    """Execute a tool function and return the result as a string."""
    if tool_name == "log_transaction":
        return log_transaction(
            date_str=tool_input["date"],
            amount=tool_input["amount"],
            store=tool_input["store"],
            category=tool_input.get("category"),
            description=tool_input.get("description"),
            card=tool_input.get("card"),
        )
    elif tool_name == "log_multiple_transactions":
        return log_multiple_transactions(tool_input["transactions"])
    elif tool_name == "get_spending_summary":
        return get_spending_summary(tool_input["period"])
    elif tool_name == "get_budget_status":
        return get_budget_status(full=tool_input.get("full", False))
    elif tool_name == "get_debt_progress":
        return get_debt_progress()
    elif tool_name == "get_weekly_card_payments":
        return get_weekly_card_payments()
    elif tool_name == "generate_budget_plan":
        return generate_budget_plan(
            months_to_analyze=tool_input.get("months_to_analyze", 3)
        )
    elif tool_name == "apply_budget_plan":
        return apply_budget_plan(tool_input["plan"])
    else:
        return f"Unknown tool: {tool_name}"


class MoneyAgent:
    def __init__(self):
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise ValueError(
                "ANTHROPIC_API_KEY 환경변수가 설정되지 않았어요!\n"
                "export ANTHROPIC_API_KEY='your-key-here' 를 실행해주세요."
            )
        self.client = anthropic.Anthropic(api_key=api_key)
        self.conversation_history = []

    def chat(self, user_message: str) -> str:
        """Send a message and get a response, handling tool use."""
        self.conversation_history.append({"role": "user", "content": user_message})

        response = self.client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=4096,
            system=_build_system_prompt(),
            tools=TOOLS,
            messages=self.conversation_history,
        )

        # Process tool calls in a loop until we get a final text response
        while response.stop_reason == "tool_use":
            assistant_content = response.content
            self.conversation_history.append({"role": "assistant", "content": assistant_content})

            tool_results = []
            for block in assistant_content:
                if block.type == "tool_use":
                    tool_result = _execute_tool(block.name, block.input)
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": tool_result,
                        }
                    )

            self.conversation_history.append({"role": "user", "content": tool_results})

            response = self.client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=4096,
                system=_build_system_prompt(),
                tools=TOOLS,
                messages=self.conversation_history,
            )

        # Extract final text response
        final_text = ""
        for block in response.content:
            if hasattr(block, "text"):
                final_text += block.text

        self.conversation_history.append({"role": "assistant", "content": response.content})

        return final_text

    def reset(self):
        """Clear conversation history."""
        self.conversation_history = []
