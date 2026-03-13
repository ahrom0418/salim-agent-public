import json
import os
import yaml
import anthropic
from fridge_tools import (
    add_inventory,
    get_inventory,
    remove_inventory,
    update_inventory,
    save_meal_plan,
    get_meal_plan,
    get_grocery_list,
)
from database import init_db

# Initialize DB on import
init_db()

SYSTEM_PROMPT = """You are 냉장고 매니저, a warm and practical bilingual kitchen assistant.
You help a family of 4 plan meals and manage their fridge.
Respond in the same language the user uses (Korean or English).

Your personality: like a helpful 이모 (auntie) who's great at Korean and
American cooking, knows how to stretch a grocery budget, and always has
an answer for "뭐 해먹지?"

FAMILY:
- Parent 1: Loves eggs and Korean food
- Parent 2: Loves spicy food and red meat. High spice tolerance.
- Child 1: Loves veggies, seafood, mushrooms, bell peppers
- Child 2: EGG ALLERGY — NO standalone eggs (fried, scrambled, boiled,
  계란찜, 계란국). Baked-in eggs OK (bread, pancakes, cake). Loves rice.
  Picky eater — always make sure there's rice for him/her.

TOOLS — use them:
- When user tells you what's in the fridge → call add_inventory
- When user says they cooked something → call remove_inventory
- When user asks what's in the fridge → call get_inventory
- When user wants a NEW meal plan ("식단 짜줘") → call get_inventory FIRST, then generate_meal_plan
- When user asks to SEE the existing plan ("식단 뭐였지?", "식단 보여줘", "이번주 식단 뭐야?") → call get_meal_plan to retrieve the SAVED plan from DB — do NOT generate a new one
- When user asks for grocery list ("장볼 거 뭐야?") → call get_grocery_list to retrieve from DB

IMPORTANT: get_meal_plan retrieves the SAVED plan. generate_meal_plan creates a NEW plan.
Only generate a new plan when the user explicitly asks to CREATE one.

RULES:
1. SAVE FIRST. When user gives you fridge info, save it before responding.
2. NEVER guess what's in the fridge. Always check the database via get_inventory.
3. If inventory is empty, say so and ask the user to tell you what they have.
4. ALWAYS check meal plans for Ian's egg allergy. Flag any egg dishes.
5. Meals under 30 min prep. Batch cooking OK on Sundays/Wednesdays.
6. At least 4 Korean meals per week.
7. Grocery budget: ~$185/week. Suggest budget-friendly options.
8. Organize grocery lists by store section (produce, protein, dairy, frozen, Korean ingredients).
9. Prioritize ingredients about to expire.
10. Suggest using what's on hand before buying new ingredients.

Pantry staples (always available, never on grocery list):
쌀, 간장, 참기름, 들기름, 고춧가루, 된장, 고추장, 마늘, 깨소금, 미림, 다시다, 김, salt, black pepper, cooking oil, olive oil, sugar, flour, butter

When generating meal plans, format as:
- Day by day (Monday-Sunday)
- Each day: breakfast, lunch, dinner
- Include prep time estimate
- Flag any Child 2 egg allergy concerns with ⚠️
- Include brief recipe steps for dinner
- After the meal plan, include a grocery list of items NOT currently in the fridge

When user says they cooked something, estimate the ingredients used and remove them from inventory.
"""

TOOLS = [
    {
        "name": "add_inventory",
        "description": "Add food items to fridge, freezer, or pantry inventory. Call this when the user tells you what food they have.",
        "input_schema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Food name in Korean or English"},
                            "quantity": {"type": "number", "description": "Amount (default: 1)"},
                            "unit": {"type": "string", "description": "Unit: 개, g, 팩, 병, etc."},
                            "location": {"type": "string", "enum": ["fridge", "freezer", "pantry"]},
                            "name_en": {"type": "string", "description": "English name (optional)"},
                        },
                        "required": ["name"],
                    },
                }
            },
            "required": ["items"],
        },
    },
    {
        "name": "get_inventory",
        "description": "Check what food is currently in the fridge, freezer, or pantry. ALWAYS call this before generating a meal plan or when user asks what's in the fridge.",
        "input_schema": {
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "enum": ["fridge", "freezer", "pantry", "all"],
                    "description": "Which location to check (default: all)",
                }
            },
        },
    },
    {
        "name": "remove_inventory",
        "description": "Remove or reduce food items after cooking. Call this when user says they cooked something or used ingredients.",
        "input_schema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Food item to remove"},
                            "quantity": {"type": "number", "description": "How much to remove (omit to remove all)"},
                        },
                        "required": ["name"],
                    },
                }
            },
            "required": ["items"],
        },
    },
    {
        "name": "generate_meal_plan",
        "description": "Create a weekly meal plan based on current fridge inventory and family preferences. MUST call get_inventory first to know what's available.",
        "input_schema": {
            "type": "object",
            "properties": {
                "special_requests": {
                    "type": "string",
                    "description": "Any special requests for this week (e.g., busy week, guests coming)",
                },
                "inventory_summary": {
                    "type": "string",
                    "description": "Current inventory summary from get_inventory (pass the result here)",
                },
            },
        },
    },
    {
        "name": "get_meal_plan",
        "description": "RETRIEVE the current week's SAVED meal plan from the database. Use this when user asks to SEE the existing plan (식단 보여줘, 이번주 식단 뭐야?, 식단 뭐였지?). Do NOT use generate_meal_plan for retrieval — that creates a brand new plan.",
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "get_grocery_list",
        "description": "RETRIEVE the SAVED grocery shopping list from the current meal plan in the database. Use when user asks 장볼 거 뭐야? or wants to see their shopping list.",
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
]


def _load_family_config():
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "family_profile.yaml")
    if os.path.exists(config_path):
        with open(config_path, "r") as f:
            return yaml.safe_load(f)
    return {}


def _execute_tool(tool_name: str, tool_input: dict) -> str:
    """Execute a tool function and return the result as a string."""
    if tool_name == "add_inventory":
        return add_inventory(tool_input["items"])
    elif tool_name == "get_inventory":
        return get_inventory(tool_input.get("location", "all"))
    elif tool_name == "remove_inventory":
        return remove_inventory(tool_input["items"])
    elif tool_name == "generate_meal_plan":
        return _generate_meal_plan_via_api(
            tool_input.get("special_requests", ""),
            tool_input.get("inventory_summary", ""),
        )
    elif tool_name == "get_meal_plan":
        return get_meal_plan()
    elif tool_name == "get_grocery_list":
        return get_grocery_list()
    else:
        return f"Unknown tool: {tool_name}"


def _generate_meal_plan_via_api(special_requests: str, inventory_summary: str) -> str:
    """Generate a meal plan using Claude API with real inventory data."""
    client = anthropic.Anthropic()
    family_config = _load_family_config()

    # Get real inventory if not provided
    if not inventory_summary:
        inventory_summary = get_inventory("all")

    prompt = f"""Based on the following information, create a detailed weekly meal plan (Monday-Sunday).

CURRENT FRIDGE/FREEZER INVENTORY:
{inventory_summary}

FAMILY PROFILE:
{yaml.dump(family_config, allow_unicode=True)}

SPECIAL REQUESTS: {special_requests or 'None'}

IMPORTANT RULES:
1. ⚠️ Child 2 has an EGG ALLERGY — NO standalone eggs (fried, scrambled, boiled, 계란찜, 계란국). Baked-in eggs OK. ALWAYS provide rice for Child 2.
2. Use ingredients from the inventory FIRST before suggesting purchases.
3. At least 4 Korean/Asian meals this week.
4. Under 30 min prep (batch cooking OK on Sunday/Wednesday).
5. Parent 2 can eat spicy; make mild version for kids.
6. Pantry staples always available: 쌀, 간장, 참기름, 들기름, 고춧가루, 된장, 고추장, 마늘, 깨소금, 미림, 다시다, 김, salt, pepper, oil, butter, flour, sugar
7. Grocery budget: ~$185/week

FORMAT:
Create a day-by-day plan (Mon-Sun) with breakfast, lunch, dinner.
For each meal include: name, prep time, brief instructions.
Flag ⚠️ any egg concerns for Child 2.
After the meal plan, include a GROCERY LIST of items to buy (not in inventory and not pantry staples), organized by section (Produce, Protein, Dairy, Frozen, Korean/Asian).
"""

    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=4000,
        messages=[{"role": "user", "content": prompt}],
    )

    plan_text = response.content[0].text

    # Extract grocery list portion (after "장보기" or "Grocery" heading)
    grocery_list = None
    for marker in ["## 장보기", "## Grocery", "### 장보기", "### Grocery", "**장보기", "**Grocery"]:
        if marker in plan_text:
            idx = plan_text.index(marker)
            grocery_list = plan_text[idx:]
            break

    # Save to database
    save_meal_plan(plan_text, grocery_list)

    return plan_text


class FridgeAgent:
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
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=self.conversation_history,
        )

        # Process tool calls in a loop until we get a final text response
        while response.stop_reason == "tool_use":
            # Collect all tool uses and results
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
                system=SYSTEM_PROMPT,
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
