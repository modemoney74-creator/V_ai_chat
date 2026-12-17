import os
import re
import sqlite3
import logging
from datetime import datetime

import httpx
from telegram import (
    Update, ReplyKeyboardMarkup, InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters,
)

# V-ai chat V4 - improved delete handling
BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
AI_API_KEY = os.getenv("AI_API_KEY")
AI_MODEL = os.getenv("AI_MODEL", "openrouter/auto")
API_URL = "https://openrouter.ai/api/v1/chat/completions"
DB_FILE = os.getenv("DB_FILE", "v_ai_database.db")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

SYSTEM_PROMPT = """
أنت V-ai chat، مساعد ذكي وودود.
- تحدث بلغة المستخدم وافهم اللهجة العراقية.
- كن مختصراً في الأسئلة البسيطة ومفصلاً عند الطلب.
- افهم سياق المحادثة الحالية فقط، ولا تخلط محادثة بأخرى.
- ساعد في البرمجة وتصميم المواقع وتطوير المشاريع خطوة بخطوة.
- لا تدّعِ أنك نفذت شيئاً لم تنفذه، وكن صريحاً عند عدم المعرفة.
"""

def db():
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def now():
    return datetime.utcnow().isoformat()

def init_db():
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL, title TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL, role TEXT NOT NULL,
            content TEXT NOT NULL, created_at TEXT NOT NULL,
            FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS user_memory (
            user_id INTEGER PRIMARY KEY, memory TEXT DEFAULT '')""")
        # Active conversation survives bot restarts.
        conn.execute("""CREATE TABLE IF NOT EXISTS active_chats (
            user_id INTEGER PRIMARY KEY, conversation_id INTEGER)""")
        # Store bot message IDs so we can try to remove visible bot replies on deletion.
        conn.execute("""CREATE TABLE IF NOT EXISTS bot_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL, chat_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE)""")

def create_conversation(user_id):
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO conversations(user_id,title,created_at,updated_at) VALUES(?,?,?,?)",
            (user_id, "محادثة جديدة", now(), now()))
        cid = cur.lastrowid
        conn.execute("INSERT OR REPLACE INTO active_chats(user_id,conversation_id) VALUES(?,?)", (user_id,cid))
        return cid

def set_active(user_id, cid):
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO active_chats(user_id,conversation_id) VALUES(?,?)", (user_id,cid))

def get_active(user_id):
    with db() as conn:
        row = conn.execute("""SELECT c.id FROM active_chats a
            JOIN conversations c ON c.id=a.conversation_id
            WHERE a.user_id=? AND c.user_id=?""", (user_id,user_id)).fetchone()
        return row["id"] if row else None

def get_conversation(cid, uid):
    with db() as conn:
        return conn.execute("SELECT * FROM conversations WHERE id=? AND user_id=?", (cid,uid)).fetchone()

def get_messages(cid, limit=12):
    with db() as conn:
        rows = conn.execute("SELECT role,content FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?", (cid,limit)).fetchall()
        return list(reversed(rows))

def save_message(cid, role, content):
    with db() as conn:
        conn.execute("INSERT INTO messages(conversation_id,role,content,created_at) VALUES(?,?,?,?)", (cid,role,content,now()))
        conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now(),cid))

def update_title(cid, title):
    with db() as conn:
        conn.execute("UPDATE conversations SET title=? WHERE id=?", (title,cid))

def make_title(message):
    title = re.sub(r"\s+", " ", message).strip()
    if len(title) > 42:
        title = title[:42].rsplit(" ",1)[0] + "..."
    return title or "محادثة جديدة"

def list_conversations(uid):
    with db() as conn:
        return conn.execute("SELECT * FROM conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT 30", (uid,)).fetchall()

def remember_bot_message(cid, chat_id, message_id):
    with db() as conn:
        conn.execute("INSERT INTO bot_messages(conversation_id,chat_id,message_id) VALUES(?,?,?)", (cid,chat_id,message_id))

def get_bot_messages(cid):
    with db() as conn:
        return conn.execute("SELECT chat_id,message_id FROM bot_messages WHERE conversation_id=?", (cid,)).fetchall()

def delete_conversation(cid, uid):
    with db() as conn:
        conn.execute("DELETE FROM conversations WHERE id=? AND user_id=?", (cid,uid))
        conn.execute("DELETE FROM active_chats WHERE user_id=? AND conversation_id=?", (uid,cid))

def get_user_memory(uid):
    with db() as conn:
        row = conn.execute("SELECT memory FROM user_memory WHERE user_id=?", (uid,)).fetchone()
        return row["memory"] if row else ""

def main_keyboard():
    return ReplyKeyboardMarkup(
        [["✨ محادثة جديدة", "📚 محادثاتي"], ["🗑 امسح كل شي"]],
        resize_keyboard=True, is_persistent=True)

def home_inline(uid):
    chats = list_conversations(uid)
    rows = []
    for c in chats[:15]:
        rows.append([InlineKeyboardButton("📖 " + c["title"][:48], callback_data=f"open:{c['id']}")])
    rows.append([InlineKeyboardButton("➕ ابدأ محادثة", callback_data="new_chat")])
    return InlineKeyboardMarkup(rows)

async def show_home(update, context, text=None):
    uid = update.effective_user.id
    if text is None:
        text = "أهلاً بيك في V-ai chat ❤️\n\nاختار محادثة سابقة حتى تكملها، أو ابدأ محادثة جديدة."
    msg = await update.effective_message.reply_text(text, reply_markup=main_keyboard())
    await update.effective_message.reply_text(
        "محادثاتك المحفوظة:" if list_conversations(uid) else "ما عندك محادثات سابقة حالياً.",
        reply_markup=home_inline(uid))
    return msg

async def new_chat(update, context):
    uid = update.effective_user.id
    cid = create_conversation(uid)
    await update.effective_message.reply_text(
        "✨ بدأت محادثة جديدة!\nاكتب رسالتك الأولى حتى نحفظها بعنوان تلقائي.",
        reply_markup=main_keyboard())

async def show_chats(update, context):
    uid = update.effective_user.id
    chats = list_conversations(uid)
    if not chats:
        await show_home(update, context, "ما عندك محادثات محفوظة حالياً ❤️")
        return
    rows = [[InlineKeyboardButton("📖 " + c["title"][:48], callback_data=f"open:{c['id']}")] for c in chats]
    rows.append([InlineKeyboardButton("➕ ابدأ محادثة", callback_data="new_chat")])
    await update.effective_message.reply_text("📚 اختار محادثة حتى تفتحها وتكمل من مكان ما وصلت:", reply_markup=InlineKeyboardMarkup(rows))

async def open_chat(update, context):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if q.data == "new_chat":
        cid = create_conversation(uid)
        await q.message.reply_text("✨ بدأت محادثة جديدة! اكتب رسالتك الأولى.", reply_markup=main_keyboard())
        return
    try:
        cid = int(q.data.split(":")[1])
    except (ValueError, IndexError):
        return
    conv = get_conversation(cid,uid)
    if not conv:
        await q.message.reply_text("المحادثة غير موجودة أو تم حذفها.")
        return
    set_active(uid,cid)
    msgs = get_messages(cid, limit=6)
    preview = "\n\n".join(("أنت: " if m["role"]=="user" else "V-ai: ") + m["content"][:250] for m in msgs)
    await q.message.reply_text(
        f"📖 فتحت محادثة: {conv['title']}\n\n{preview or 'هذه محادثة جديدة.'}\n\nتقدر تكمل الكتابة هنا.",
        reply_markup=main_keyboard())

async def ask_delete(update, context):
    uid = update.effective_user.id
    cid = get_active(uid)
    # Save the user's delete-command message so we can try to remove it too.
    if cid and update.effective_message:
        try:
            remember_bot_message(cid, update.effective_chat.id, update.effective_message.message_id)
        except Exception:
            pass
    if not cid:
        await show_home(update, context, "ماكو محادثة مفتوحة حالياً. اختار محادثة من المحفوظات أو ابدأ وحدة جديدة.")
        return
    conv = get_conversation(cid,uid)
    if not conv:
        await show_home(update, context, "ماكو محادثة مفتوحة حالياً.")
        return
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("نعم، احذفها", callback_data="delete_yes"),
        InlineKeyboardButton("إلغاء", callback_data="delete_no")
    ]])
    await update.effective_message.reply_text(
        f"تحذف محادثة «{conv['title']}» من المحفوظات؟\nراح تبقى باقي محادثاتك مثل ما هي.",
        reply_markup=kb)

async def delete_callback(update, context):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if q.data == "delete_no":
        try:
            await q.message.delete()
        except Exception:
            await q.edit_message_text("تم إلغاء الحذف.")
        return
    cid = get_active(uid)
    if not cid:
        try: await q.message.delete()
        except Exception: pass
        await q.message.reply_text("ماكو محادثة مفتوحة للحذف.", reply_markup=main_keyboard())
        return

    # Best-effort removal of tracked user messages and bot replies for this conversation.
    # Telegram may reject deletion for messages outside its allowed deletion window.
    for item in get_bot_messages(cid):
        try:
            await context.bot.delete_message(chat_id=item["chat_id"], message_id=item["message_id"])
        except Exception:
            pass
    delete_conversation(cid,uid)
    try:
        await q.message.delete()
    except Exception:
        pass
    await show_home(q, context, "🧹 انحذفت المحادثة الحالية من المحفوظات.\n\nاختار محادثة ثانية أو ابدأ محادثة جديدة.")

async def ask_ai(uid, cid, message):
    history = get_messages(cid,12)
    memory = get_user_memory(uid)
    system = SYSTEM_PROMPT + (("\n\nمعلومات عامة محفوظة عن المستخدم:\n"+memory) if memory else "")
    payload_messages = [{"role":"system","content":system}]
    payload_messages += [{"role":m["role"],"content":m["content"]} for m in history]
    payload_messages.append({"role":"user","content":message})
    headers = {
        "Authorization":f"Bearer {AI_API_KEY}",
        "Content-Type":"application/json",
        "HTTP-Referer":"https://github.com/modemoney74-creator/V_ai_chat",
        "X-Title":"V-ai chat"
    }
    payload = {"model":AI_MODEL,"messages":payload_messages,"temperature":0.7,"max_tokens":1200}
    async with httpx.AsyncClient(timeout=75) as client:
        response = await client.post(API_URL,headers=headers,json=payload)
        response.raise_for_status()
        data = response.json()
    answer = data["choices"][0]["message"]["content"]
    if isinstance(answer,list):
        answer = "\n".join(x.get("text","") for x in answer if x.get("type")=="text")
    if not isinstance(answer,str) or not answer.strip():
        raise ValueError("Empty AI response")
    answer = answer.strip()
    if not history:
        update_title(cid,make_title(message))
    save_message(cid,"user",message)
    save_message(cid,"assistant",answer)
    return answer

async def chat(update, context):
    uid = update.effective_user.id
    message = update.message.text.strip()
    # Match the delete command even if the emoji is at the end or omitted.
    command_text = re.sub(r"[^\\u0600-\\u06FF\\s]", " ", message)
    command_text = re.sub(r"\\s+", " ", command_text).strip()
    if "امسح كل شي" in command_text or "امسح كل شيء" in command_text or "مسح كل شي" in command_text:
        await ask_delete(update,context); return
    if message in ["✨ محادثة جديدة","محادثة جديدة"]:
        await new_chat(update,context); return
    if message in ["📚 محادثاتي","محادثاتي"]:
        await show_chats(update,context); return
    if not BOT_TOKEN or not AI_API_KEY:
        await update.message.reply_text("إعدادات البوت غير مكتملة."); return
    cid = get_active(uid)
    if not cid:
        cid = create_conversation(uid)
    # Track the user's message as well as the bot's replies for deletion.
    remember_bot_message(cid, update.effective_chat.id, update.message.message_id)
    await context.bot.send_chat_action(chat_id=update.effective_chat.id,action="typing")
    try:
        answer = await ask_ai(uid,cid,message)
        for i in range(0,len(answer),4000):
            sent = await update.message.reply_text(answer[i:i+4000],reply_markup=main_keyboard())
            remember_bot_message(cid,update.effective_chat.id,sent.message_id)
    except httpx.HTTPStatusError as e:
        logging.error("OpenRouter error: %s",e.response.text[:500])
        await update.message.reply_text("صار خلل بالاتصال بالذكاء الاصطناعي. حاول بعد شوي 🙏",reply_markup=main_keyboard())
    except Exception:
        logging.exception("Chat error")
        await update.message.reply_text("صار خطأ غير متوقع. حاول مرة ثانية.",reply_markup=main_keyboard())

async def start(update, context):
    # Do not create an empty conversation on /start.
    await show_home(update,context)

async def reset(update, context):
    await ask_delete(update,context)

async def chats_command(update, context):
    await show_chats(update,context)

async def help_command(update, context):
    await update.message.reply_text(
        "❤️ V-ai chat\n/start القائمة الرئيسية\n/new محادثة جديدة\n/chats محادثاتي\n/reset حذف المحادثة الحالية\n/help المساعدة",
        reply_markup=main_keyboard())

def main():
    if not BOT_TOKEN: raise RuntimeError("BOT_TOKEN is missing")
    if not AI_API_KEY: raise RuntimeError("AI_API_KEY is missing")
    init_db()
    app = Application.builder().token(BOT_TOKEN).concurrent_updates(False).build()
    app.add_handler(CommandHandler("start",start))
    app.add_handler(CommandHandler("new",new_chat))
    app.add_handler(CommandHandler("chats",chats_command))
    app.add_handler(CommandHandler("reset",reset))
    app.add_handler(CommandHandler("help",help_command))
    app.add_handler(CallbackQueryHandler(open_chat,pattern=r"^(open:|new_chat$)"))
    app.add_handler(CallbackQueryHandler(delete_callback,pattern=r"^delete_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,chat))
    logging.info("V-ai chat V4 started!")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
    
