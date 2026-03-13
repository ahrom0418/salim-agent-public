# 알뜰이 (Al-tteul-i) — Bilingual Household AI Assistant

Two AI-powered agents for managing a household budget and meals, built for Korean-American families (bilingual Korean/English).

- 🥬 **냉장고 매니저** — Track fridge inventory, generate weekly meal plans, create grocery lists
- 💰 **돈 지킴이** — Log spending, track budget vs actual, visualize debt payoff progress

## Features

- **Bilingual** (Korean/English) conversational interface — responds in whatever language you type
- **Meal planning** with dietary restriction support (allergies, preferences per family member)
- **Smart merchant auto-categorization** — learns your stores from `merchants.py`
- **Debt avalanche payoff tracker** with milestones and celebrations
- **Weekly spending summaries** with budget alerts (⚠️ 80%, 🚨 100%+)
- **CSV import** for bank statements
- **Statement image parsing** via Claude Vision API
- **Download meal plans** and grocery lists as files
- **Export budget reports** to Excel (.xlsx)
- **Phone-accessible** via Gradio share URLs
- **Budget planning tool** — analyzes real spending patterns and suggests two budget options (Realistic vs Aggressive)

## Tech Stack

- **Python 3.11+**
- **Anthropic Claude API** (Sonnet) with tool use / function calling
- **Gradio** (web interface)
- **SQLite** via SQLAlchemy
- **PyYAML** for configuration
- **openpyxl** for Excel export

## Setup

```bash
git clone https://github.com/YOUR_USERNAME/altteuli.git
cd altteuli
pip install -r requirements.txt
```

Edit config files with YOUR family info:
- `config/family_profile.yaml` — family members, dietary needs, preferred stores
- `config/budget_targets.yaml` — income, budget targets, debts to track

Set your API key:
```bash
export ANTHROPIC_API_KEY="your-key-here"
```

## Run

```bash
# Meal planner (port 7870)
python fridge_app.py

# Budget tracker (port 7871)
python money_app.py
```

Access from phone: use the `gradio.live` URL shown in terminal.

## Architecture

```
├── 🥬 Fridge Manager
│   ├── fridge_app.py          (Gradio UI — chat + inventory + meal plans)
│   ├── fridge_agent.py        (Claude API + tool use)
│   └── fridge_tools.py        (DB operations for inventory/meals)
├── 💰 Money Guardian
│   ├── money_app.py           (Gradio UI — chat + dashboard + CSV import)
│   ├── money_agent.py         (Claude API + tool use)
│   └── money_tools.py         (DB operations for spending/budget)
├── 🔗 Shared
│   ├── database.py            (SQLAlchemy models + DB setup)
│   └── merchants.py           (Store → category auto-mapping)
└── ⚙️ Config
    ├── family_profile.yaml    (Family members, dietary needs, stores)
    └── budget_targets.yaml    (Income, budgets, debt payoff plan)
```

Both apps share the same SQLite database (`data/salim.db`), so grocery purchases can be tracked by both the fridge manager and budget tracker.

## How It Works

### 🥬 Fridge Manager

Talk to it naturally:
- "냉장고에 삼겹살, 두부, 양파 있어" → saves to inventory
- "이번주 식단 짜줘" → generates a full weekly meal plan using what's on hand
- "김치찌개 해먹었어" → deducts ingredients from inventory
- "장볼 거 뭐야?" → shows grocery list based on meal plan gaps

### 💰 Money Guardian

Talk to it naturally:
- "코스트코에서 $142 썼어" → saves transaction, shows budget impact
- "이번 달 얼마 썼어?" → real spending summary by category
- "예산 보여줘" → budget vs actual with color-coded status
- "카드 상환 어떻게 돼?" → debt payoff progress with milestones
- Upload a bank CSV → auto-categorizes all transactions

## Customization

### Family Profile (`config/family_profile.yaml`)

Add your family members with their dietary preferences and restrictions:

```yaml
family:
  members:
    - name: "Parent 1"
      role: parent
      preferences: "Loves Korean food"
      restrictions: null
    - name: "Child 1"
      role: child
      preferences: "Loves rice"
      restrictions: "Egg allergy (baked-in OK, standalone NO)"
```

### Budget Targets (`config/budget_targets.yaml`)

Set your income, fixed expenses, and variable budget categories:

```yaml
income:
  total: 10000

monthly_budgets:
  groceries:
    target: 600
  dining_out:
    target: 150
```

### Merchant Mapping (`merchants.py`)

Add your local stores so transactions get auto-categorized:

```python
MERCHANT_CATEGORIES = {
    "costco": "groceries",
    "doordash": "dining_out",
    "your local store": "groceries",
}
```

### Card Tracking (`money_tools.py`)

Customize `CARD_NAMES`, `ACCOUNTS`, and `WEEKLY_PAYOFF_CARDS` with your actual cards.

## How It Was Built

Built with [Claude Code](https://claude.com/claude-code) as a personal project. Started with a simple spending tracker, grew into two coordinated AI agents. The key insight: separating fridge management from budget tracking (but sharing the same database) made both agents more focused and reliable.

Key patterns:
- **Tool use** (function calling) ensures the agent always saves data before discussing it
- **Config-driven prompts** — system prompts read from YAML so you customize config, not code
- **Longest-first matching** in `merchants.py` prevents short keywords from stealing matches

## License

MIT
