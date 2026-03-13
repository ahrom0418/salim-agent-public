import os
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / ".env", override=True)
import gradio as gr
import tempfile
from datetime import date
from fridge_agent import FridgeAgent
from fridge_tools import get_meal_plan, get_grocery_list, has_current_meal_plan, format_grocery_for_phone
from database import init_db

init_db()

# Global agent instance
_agent = None


def _get_agent() -> FridgeAgent:
    global _agent
    if _agent is None:
        _agent = FridgeAgent()
    return _agent


def respond(message: dict, history: list):
    """Handle a chat message and return the response + update download buttons."""
    text = message.get("text", "") if isinstance(message, dict) else str(message)
    if not text.strip():
        return "", gr.skip(), gr.skip()

    try:
        agent = _get_agent()
        response = agent.chat(text)
    except ValueError as e:
        response = str(e)
    except Exception as e:
        response = f"오류가 발생했어요: {str(e)}"

    # Check if a meal plan now exists (may have just been generated or already saved)
    plan_exists = has_current_meal_plan()
    btn_visible = gr.update(visible=plan_exists)

    return response, btn_visible, btn_visible


def download_meal_plan():
    """Generate and return a downloadable meal plan markdown file."""
    plan_text = get_meal_plan()
    if "없어요" in plan_text or "만들어" in plan_text:
        # No plan exists — return None so nothing downloads
        return None

    today = date.today()
    filename = f"식단표_{today.strftime('%m월%d일')}.md"
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".md", prefix="meal_plan_", delete=False, encoding="utf-8"
    )
    tmp.write(f"# 🥬 이번주 식단표 ({today.month}/{today.day})\n\n")
    tmp.write(plan_text)
    tmp.close()
    return tmp.name


def download_grocery_list():
    """Generate and return a downloadable phone-friendly grocery list."""
    raw_list = get_grocery_list()
    if "없어요" in raw_list or "만들어" in raw_list:
        return None

    formatted = format_grocery_for_phone(raw_list)

    today = date.today()
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", prefix="grocery_list_", delete=False, encoding="utf-8"
    )
    tmp.write(formatted)
    tmp.close()
    return tmp.name


# Check for API key early
if not os.environ.get("ANTHROPIC_API_KEY"):
    print("\n⚠️  ANTHROPIC_API_KEY 환경변수가 설정되지 않았어요!")
    print("실행 전에 다음을 실행해주세요:")
    print('  export ANTHROPIC_API_KEY="your-key-here"\n')

# Startup message
plan_exists_on_start = has_current_meal_plan()
if plan_exists_on_start:
    startup_note = "📋 이번주 식단이 있어요! '식단 보여줘'라고 하시면 보여드릴게요."
else:
    startup_note = "냉장고에 뭐 있는지 알려주시면 이번주 식단 짜드릴게요!"

description = f"🥬 냉장고 재료를 알려주면 식단을 짜드려요! Korean or English OK.\n\n**{startup_note}**"

# Build custom Blocks UI
with gr.Blocks(
    title="🥬 냉장고 매니저",
    head="<title>🥬 냉장고 매니저</title>",
    js="() => { document.title = '🥬 냉장고 매니저'; }",
    fill_height=True,
) as demo:
    gr.Markdown("# 🥬 냉장고 매니저")
    gr.Markdown(description)

    chatbot = gr.Chatbot(label="냉장고 매니저", scale=1)
    msg = gr.Textbox(
        placeholder="냉장고에 뭐 있는지 알려주세요! (예: 삼겹살, 두부, 양파 있어)",
        label="메시지",
        autofocus=True,
    )

    with gr.Row():
        btn_meal = gr.DownloadButton(
            "📥 식단표 다운로드",
            visible=plan_exists_on_start,
            variant="secondary",
            size="sm",
        )
        btn_grocery = gr.DownloadButton(
            "📥 장보기 리스트 다운로드",
            visible=plan_exists_on_start,
            variant="secondary",
            size="sm",
        )

    with gr.Row():
        examples = gr.Examples(
            examples=[
                "안녕!",
                "냉장고에 삼겹살 1팩, 두부 2개, 양파 3개, 김치 있어",
                "냉장고에 뭐 있어?",
                "이번주 식단 짜줘",
                "식단 보여줘",
                "김치찌개 해먹었어",
                "장볼 거 뭐야?",
            ],
            inputs=msg,
        )

    # Wire up chat
    def user_submit(user_message, history):
        """Add user message to history and clear input."""
        text = user_message.get("text", "") if isinstance(user_message, dict) else str(user_message)
        if not text.strip():
            return "", history
        history = history + [{"role": "user", "content": text}]
        return "", history

    def bot_respond(history):
        """Generate bot response and update download button visibility."""
        if not history:
            return history, gr.update(), gr.update()

        last_user_msg = history[-1]["content"]

        try:
            agent = _get_agent()
            response = agent.chat(last_user_msg)
        except ValueError as e:
            response = str(e)
        except Exception as e:
            response = f"오류가 발생했어요: {str(e)}"

        history = history + [{"role": "assistant", "content": response}]

        plan_exists = has_current_meal_plan()
        return history, gr.update(visible=plan_exists), gr.update(visible=plan_exists)

    msg.submit(
        fn=user_submit,
        inputs=[msg, chatbot],
        outputs=[msg, chatbot],
    ).then(
        fn=bot_respond,
        inputs=[chatbot],
        outputs=[chatbot, btn_meal, btn_grocery],
    )

    # Wire up download buttons
    btn_meal.click(fn=download_meal_plan, inputs=[], outputs=[btn_meal])
    btn_grocery.click(fn=download_grocery_list, inputs=[], outputs=[btn_grocery])


if __name__ == "__main__":
    demo.launch(server_name="0.0.0.0", share=False, server_port=7870)
