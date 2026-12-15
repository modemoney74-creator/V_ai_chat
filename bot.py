import os
import json
import httpx
import asyncio
import logging

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# إعدادات البوت
BOT_TOKEN = os.getenv("BOT_TOKEN")
AI_API_KEY = os.getenv("AI_API_KEY")
AI_MODEL = os.getenv("AI_MODEL", "openrouter/auto")

API_URL = "https://openrouter.ai/api/v1/chat/completions"
DB_FILE = "memory.json"

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)

SYSTEM_PROMPT = """
أنت V-ai chat، مساعد ذكاء اصطناعي ذكي وودود.
تحدث مع المستخدم باللغة التي يستخدمها.
افهم اللهجة العراقية وأجب بها بشكل طبيعي عندما يستخدمها.
كن دقيقاً ومفيداً وواضحاً.
ساعد في البرمجة والكتابة والتحليل والتعلم.
لا تدّعِ أنك بحثت في الإنترنت أو نفذت شيئاً إذا لم تفعل.
إذا لم تعرف الإجابة، قل ذلك بصراحة.
"""


def load_memory():
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_memory():
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(DB, f, ensure_ascii=False, indent=2)


DB = load_memory()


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
            part.get("text", "")
            for part in answer
            if part.get("type") == "text"
        )

    history.extend([
        {"role": "user", "content": message},
        {"role": "assistant", "content": answer},
    ])

    DB[str(user_id)] = history[-20:]
    save_memory()

    return answer


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بيك في V-ai chat ❤️\n\n"
        "أنا مساعدك الذكي. اسألني أي سؤال ونبدأ!"
    )


async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    DB.pop(str(update.effective_user.id), None)
    save_memory()
    await update.message.reply_text("تم مسح ذاكرتك بنجاح 🧹")


async def chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    message = update.message.text.strip()

    if not BOT_TOKEN or not AI_API_KEY:
        await update.message.reply_text(
            "إعدادات البوت غير مكتملة. تواصل مع الإدارة."
        )
        return

    if not message:
        return

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id,
        action="typing"
    )

    try:
        answer = await ask(user_id, message)

        # تقسيم الردود الطويلة
        for i in range(0, len(answer), 4000):
            await update.message.reply_text(answer[i:i + 4000])

    except httpx.HTTPStatusError as e:
        logging.error("AI API error: %s", e.response.text[:500])
        await update.message.reply_text(
            "صار خلل بالاتصال بالذكاء الاصطناعي. حاول بعد شوي 🙏"
        )

    except Exception:
        logging.exception("Chat error")
        await update.message.reply_text(
            "صار خطأ غير متوقع. حاول مرة ثانية."
        )


def main():
    if not BOT_TOKEN or not AI_API_KEY:
        raise RuntimeError("BOT_TOKEN و AI_API_KEY مطلوبان")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("reset", reset))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, chat)
    )

    print("V-ai chat is running...")
    app.run_polling()



def main():
    if not BOT_TOKEN or not AI_API_KEY:
        raise RuntimeError("BOT_TOKEN و AI_API_KEY مطلوبان")

    host = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    port = int(os.environ.get("PORT", "10000"))

    if not host:
        raise RuntimeError("Render hostname is missing")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("reset", reset))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, chat)
    )

    print("V-ai chat is starting on Render...")

    app.run_webhook(
        listen="0.0.0.0",
        port=port,
        url_path=BOT_TOKEN,
        webhook_url=f"https://{host}/{BOT_TOKEN}",
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    main()
    
  
