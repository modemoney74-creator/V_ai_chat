import os
import json
import logging
import httpx

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
AI_API_KEY = os.getenv("AI_API_KEY")
AI_MODEL = os.getenv("AI_MODEL", "openrouter/auto")

API_URL = "https://openrouter.ai/api/v1/chat/completions"
DB_FILE = "memory.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

logging.getLogger("httpx").setLevel(logging.WARNING)

SYSTEM_PROMPT = """
أنت V-ai chat، مساعد ذكاء اصطناعي ذكي وودود.
تحدث مع المستخدم باللغة التي يستخدمها.
افهم اللهجة العراقية وأجب بها بصورة طبيعية.
ساعد في البرمجة والكتابة والتحليل والتعلم.
كن دقيقاً وواضحاً وصريحاً.
لا تدّعِ تنفيذ شيء لم تنفذه.
"""

def load_memory():
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

DB = load_memory()

def save_memory():
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(DB, f, ensure_ascii=False, indent=2)

async def ask(user_id, message):
    history = DB.get(str(user_id), [])

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT}
    ]

    messages.extend(history[-16:])
    messages.append({"role": "user", "content": message})

    headers = {
        "Authorization": f"Bearer {AI_API_KEY}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": AI_MODEL,
        "messages": messages,
    }

    async with httpx.AsyncClient(timeout=90) as client:
        response = await client.post(
            API_URL,
            headers=headers,
            json=payload
        )
        response.raise_for_status()
        data = response.json()

    answer = data["choices"][0]["message"]["content"]

    if isinstance(answer, list):
        answer = "\n".join(
            p.get("text", "")
            for p in answer
            if p.get("type") == "text"
        )

    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("Empty AI response")

    history.extend([
        {"role": "user", "content": message},
        {"role": "assistant", "content": answer},
    ])

    DB[str(user_id)] = history[-20:]
    save_memory()

    return answer

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بيك في V-ai chat ❤️\n"
        "أنا مساعدك الذكي، اسألني أي سؤال ونبدأ!"
    )

async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    DB.pop(str(update.effective_user.id), None)
    save_memory()
    await update.message.reply_text("تم مسح ذاكرتك بنجاح 🧹")

async def chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    message = update.message.text.strip()

    if not message:
        return

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id,
        action="typing"
    )

    try:
        answer = await ask(user_id, message)

        for i in range(0, len(answer), 4000):
            await update.message.reply_text(answer[i:i + 4000])

    except httpx.HTTPStatusError as e:
        logging.error("OpenRouter error: %s", e.response.text[:500])
        await update.message.reply_text(
            "صار خلل بالذكاء الاصطناعي. حاول بعد شوي 🙏"
        )

    except Exception:
        logging.exception("Chat error")
        await update.message.reply_text(
            "صار خطأ غير متوقع. حاول مرة ثانية."
        )

def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if not AI_API_KEY:
        raise RuntimeError("AI_API_KEY is missing")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("reset", reset))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, chat)
    )

    logging.info("V-ai chat is starting with polling...")

    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
    
