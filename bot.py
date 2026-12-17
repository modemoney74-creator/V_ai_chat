import os
import re
import sqlite3
import logging
from datetime import datetime

import httpx
from telegram import (
    Update,
    ReplyKeyboardMarkup,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# =====================================
# V-ai chat V2
# =====================================

BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
AI_API_KEY = os.getenv("AI_API_KEY")

AI_MODEL = os.getenv("AI_MODEL", "openrouter/auto")
API_URL = "https://openrouter.ai/api/v1/chat/completions"

DB_FILE = os.getenv("DB_FILE", "v_ai_database.db")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

logging.getLogger("httpx").setLevel(logging.WARNING)

SYSTEM_PROMPT = """
أنت V-ai chat، مساعد ذكي وودود ومتطور.

قواعدك:
- تحدث بلغة المستخدم.
- افهم اللهجة العراقية وتحدث بها بشكل طبيعي.
- كن سريعاً في الأسئلة البسيطة والسوالف.
- لا تطل الإجابة إذا كان السؤال بسيطاً.
- قدم شرحاً مفصلاً عندما يطلب المستخدم ذلك.
- افهم سياق المحادثة والموضوع الذي يتحدث عنه المستخدم.
- إذا قال المستخدم أضف شيئاً إلى مشروع سابق، افهم المقصود من سياق المحادثة.
- ساعد في البرمجة وتصميم المواقع وصفحات الهبوط.
- ساعد في كتابة الأكواد وتطوير المشاريع خطوة بخطوة.
- لا تدّعِ أنك نفذت شيئاً لم تنفذه.
- إذا لم تعرف الإجابة، كن صريحاً.
"""

# =====================================
# Database
# =====================================

def db():
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(conversation_id)
                REFERENCES conversations(id)
                ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS user_memory (
                user_id INTEGER PRIMARY KEY,
                memory TEXT DEFAULT ''
            )
        """)


def now():
    return datetime.utcnow().isoformat()


def create_conversation(user_id):
    with db() as conn:
        cursor = conn.execute("""
            INSERT INTO conversations
            (user_id, title, created_at, updated_at)
            VALUES (?, ?, ?, ?)
        """, (
            user_id,
            "محادثة جديدة",
            now(),
            now()
        ))

        return cursor.lastrowid


def get_conversation(conversation_id, user_id):
    with db() as conn:
        return conn.execute("""
            SELECT * FROM conversations
            WHERE id=? AND user_id=?
        """, (conversation_id, user_id)).fetchone()


def get_active(context, user_id):
    conversation_id = context.user_data.get("active_chat")

    if conversation_id:
        conversation = get_conversation(
            conversation_id, user_id
        )

        if conversation:
            return conversation_id

    conversation_id = create_conversation(user_id)

    context.user_data["active_chat"] = conversation_id

    return conversation_id


def get_messages(conversation_id, limit=12):
    with db() as conn:
        rows = conn.execute("""
            SELECT role, content FROM messages
            WHERE conversation_id=?
            ORDER BY id DESC LIMIT ?
        """, (conversation_id, limit)).fetchall()

    return list(reversed(rows))


def save_message(conversation_id, role, content):
    with db() as conn:
        conn.execute("""
            INSERT INTO messages
            (conversation_id, role, content, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            conversation_id,
            role,
            content,
            now()
        ))

        conn.execute("""
            UPDATE conversations
            SET updated_at=?
            WHERE id=?
        """, (now(), conversation_id))


def make_title(message):
    title = re.sub(r"\s+", " ", message).strip()

    title = re.sub(
        r"^(مرحبا|هلا|السلام عليكم|شلونك|هاي)\s*",
        "",
        title,
        flags=re.IGNORECASE
    )

    if not title:
        return "محادثة جديدة"

    if len(title) > 42:
        title = title[:42].rsplit(" ", 1)[0] + "..."

    return title


def update_title(conversation_id, title):
    with db() as conn:
        conn.execute("""
            UPDATE conversations
            SET title=?
            WHERE id=?
        """, (title, conversation_id))


def list_conversations(user_id):
    with db() as conn:
        return conn.execute("""
            SELECT * FROM conversations
            WHERE user_id=?
            ORDER BY updated_at DESC
            LIMIT 30
        """, (user_id,)).fetchall()


def delete_conversation(conversation_id, user_id):
    with db() as conn:
        conn.execute("""
            DELETE FROM messages
            WHERE conversation_id=?
            AND conversation_id IN (
                SELECT id FROM conversations
                WHERE id=? AND user_id=?
            )
        """, (conversation_id, conversation_id, user_id))

        conn.execute("""
            DELETE FROM conversations
            WHERE id=? AND user_id=?
        """, (conversation_id, user_id))


# =====================================
# User memory
# =====================================

def get_user_memory(user_id):
    with db() as conn:
        row = conn.execute("""
            SELECT memory FROM user_memory
            WHERE user_id=?
        """, (user_id,)).fetchone()

    return row["memory"] if row else ""


# =====================================
# Main menu
# =====================================

def main_keyboard():
    return ReplyKeyboardMarkup(
        [
            ["✨ محادثة جديدة", "📚 محادثاتي"],
            ["🗑 امسح كل شي"],
        ],
        resize_keyboard=True,
        is_persistent=True
    )


async def show_home(update, context, text=None):
    if text is None:
        text = (
            "أهلاً بيك في V-ai chat ❤️\n\n"
            "أنا مساعدك الذكي.\n"
            "اختار محادثة جديدة أو ارجع لمحادثاتك السابقة."
        )

    await update.effective_message.reply_text(
        text,
        reply_markup=main_keyboard()
    )


# =====================================
# New conversation
# =====================================

async def new_chat(update, context):
    user_id = update.effective_user.id

    conversation_id = create_conversation(user_id)

    context.user_data["active_chat"] = conversation_id

    await show_home(
        update,
        context,
        "✨ بدأت محادثة جديدة!\n"
        "احچيلي شنو الموضوع اللي تريد نشتغل عليه."
    )


# =====================================
# List conversations
# =====================================

async def show_chats(update, context):
    user_id = update.effective_user.id
    chats = list_conversations(user_id)

    if not chats:
        await update.effective_message.reply_text(
            "ما عندك محادثات محفوظة حالياً ❤️",
            reply_markup=main_keyboard()
        )
        return

    buttons = []

    active_id = context.user_data.get("active_chat")

    for chat in chats:
        title = chat["title"]

        if chat["id"] == active_id:
            title = "🟢 " + title

        buttons.append([
            InlineKeyboardButton(
                title[:55],
                callback_data=f"open:{chat['id']}"
            )
        ])

    await update.effective_message.reply_text(
        "📚 محادثاتك السابقة:\n"
        "اختار المحادثة اللي تريد تكملها.",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


# =====================================
# Open old conversation
# =====================================

async def open_chat(update, context):
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    try:
        conversation_id = int(query.data.split(":")[1])
    except (ValueError, IndexError):
        return

    conversation = get_conversation(
        conversation_id, user_id
    )

    if not conversation:
        await query.message.reply_text(
            "هذه المحادثة غير موجودة."
        )
        return

    context.user_data["active_chat"] = conversation_id

    messages = get_messages(conversation_id, limit=4)

    preview = ""

    for msg in messages:
        label = "أنت" if msg["role"] == "user" else "V-ai"
        content = msg["content"][:180]

        preview += f"\n\n{label}: {content}"

    await query.message.reply_text(
        f"📖 رجعنا إلى: {conversation['title']}\n"
        f"{preview}\n\n"
        "تقدر تكمل من هنا ❤️",
        reply_markup=main_keyboard()
    )


# =====================================
# Delete current conversation
# =====================================

async def ask_delete(update, context):
    user_id = update.effective_user.id
    conversation_id = get_active(context, user_id)

    conversation = get_conversation(
        conversation_id, user_id
    )

    if not conversation:
        await new_chat(update, context)
        return

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "نعم، امسحها",
                callback_data="delete_yes"
            ),
            InlineKeyboardButton(
                "إلغاء",
                callback_data="delete_no"
            )
        ]
    ])

    await update.effective_message.reply_text(
        "هل تريد حذف المحادثة الحالية؟\n\n"
        f"📖 {conversation['title']}\n\n"
        "سيتم حذف رسائلها من سجل المحادثات، "
        "أما محادثاتك الأخرى فستبقى محفوظة.",
        reply_markup=keyboard
    )


async def delete_callback(update, context):
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if query.data == "delete_no":
        await query.edit_message_text(
            "تم إلغاء الحذف ❤️"
        )
        return

    if query.data == "delete_yes":
        conversation_id = context.user_data.get(
            "active_chat"
        )

        if conversation_id:
            delete_conversation(
                conversation_id,
                user_id
            )

        new_id = create_conversation(user_id)

        context.user_data["active_chat"] = new_id

        await query.edit_message_text(
            "🧹 تم حذف المحادثة الحالية ورسائلها.\n"
            "محادثاتك السابقة الأخرى لم تُحذف."
        )

        await query.message.reply_text(
            "✨ رجعنا للبداية!\n"
            "اكتب /start أو ابدأ محادثة جديدة.",
            reply_markup=main_keyboard()
        )


# =====================================
# AI engine
# =====================================

async def ask_ai(user_id, conversation_id, message):
    history = get_messages(conversation_id)

    memory = get_user_memory(user_id)

    system = SYSTEM_PROMPT

    if memory:
        system += "\n\nمعلومات واهتمامات سابقة للمستخدم:\n" + memory

    messages = [
        {
            "role": "system",
            "content": system
        }
    ]

    for item in history:
        messages.append({
            "role": item["role"],
            "content": item["content"]
        })

    messages.append({
        "role": "user",
        "content": message
    })

    headers = {
        "Authorization": f"Bearer {AI_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/modemoney74-creator/V_ai_chat",
        "X-Title": "V-ai chat"
    }

    payload = {
        "model": AI_MODEL,
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 1200
    }

    async with httpx.AsyncClient(timeout=75) as client:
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
            item.get("text", "")
            for item in answer
            if item.get("type") == "text"
        )

    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("Empty AI response")

    answer = answer.strip()

    # Save the first message as the automatic title.
    if not history:
        update_title(
            conversation_id,
            make_title(message)
        )

    save_message(
        conversation_id,
        "user",
        message
    )

    save_message(
        conversation_id,
        "assistant",
        answer
    )

    return answer


# =====================================
# Text messages
# =====================================

async def chat(update, context):
    user_id = update.effective_user.id
    message = update.message.text.strip()

    if not message:
        return

    # Main menu buttons
    if message in ["✨ محادثة جديدة", "محادثة جديدة"]:
        await new_chat(update, context)
        return

    if message in ["📚 محادثاتي", "محادثاتي"]:
        await show_chats(update, context)
        return

    if message in ["🗑 امسح كل شي", "امسح كل شي"]:
        await ask_delete(update, context)
        return

    if not BOT_TOKEN or not AI_API_KEY:
        await update.message.reply_text(
            "إعدادات البوت غير مكتملة."
        )
        return

    conversation_id = get_active(
        context,
        user_id
    )

    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id,
        action="typing"
    )

    try:
        answer = await ask_ai(
            user_id,
            conversation_id,
            message
        )

        for i in range(0, len(answer), 4000):
            await update.message.reply_text(
                answer[i:i + 4000],
                reply_markup=main_keyboard()
            )

    except httpx.HTTPStatusError as error:
        logging.error(
            "OpenRouter error: %s",
            error.response.text[:500]
        )

        await update.message.reply_text(
            "صار خلل بالاتصال بالذكاء الاصطناعي. "
            "حاول بعد شوي 🙏"
        )

    except Exception:
        logging.exception("Chat error")

        await update.message.reply_text(
            "صار خطأ غير متوقع. حاول مرة ثانية."
        )


# =====================================
# Commands
# =====================================

async def start(update, context):
    user_id = update.effective_user.id

    get_active(context, user_id)

    await show_home(update, context)


async def reset(update, context):
    await ask_delete(update, context)


async def chats_command(update, context):
    await show_chats(update, context)


async def help_command(update, context):
    await update.message.reply_text(
        "❤️ V-ai chat V2\n\n"
        "/start - القائمة الرئيسية\n"
        "/new - محادثة جديدة\n"
        "/chats - محادثاتي\n"
        "/reset - حذف المحادثة الحالية\n"
        "/help - المساعدة",
        reply_markup=main_keyboard()
    )


# =====================================
# Run
# =====================================

def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if not AI_API_KEY:
        raise RuntimeError("AI_API_KEY is missing")

    init_db()

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .concurrent_updates(False)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("new", new_chat))
    app.add_handler(CommandHandler("chats", chats_command))
    app.add_handler(CommandHandler("reset", reset))
    app.add_handler(CommandHandler("help", help_command))

    app.add_handler(
        CallbackQueryHandler(
            open_chat,
            pattern=r"^open:"
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            delete_callback,
            pattern=r"^delete_"
        )
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            chat
        )
    )

    logging.info("V-ai chat V2 started!")

    app.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
    
