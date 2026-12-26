import asyncio
import os
import random
import sqlite3
from contextlib import closing

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.exceptions import TelegramBadRequest

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0") or "0")
if not TOKEN:
    raise RuntimeError("Set BOT_TOKEN in the hosting platform's environment variables.")

bot = Bot(TOKEN)
dp = Dispatcher()
DB = "secret_stranger.db"

def db():
    return sqlite3.connect(DB)

def init_db():
    with closing(db()) as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, language TEXT DEFAULT 'English',
            gender TEXT DEFAULT 'Not specified', preference TEXT DEFAULT 'Anyone')""")
        con.execute("""CREATE TABLE IF NOT EXISTS blocks(
            user_id INTEGER, blocked_id INTEGER, PRIMARY KEY(user_id, blocked_id))""")
        con.execute("""CREATE TABLE IF NOT EXISTS reports(
            reporter INTEGER, reported INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        con.commit()

# Simple in-memory matching. Waiting users and active chats reset when the service restarts.
waiting = set()
partner = {}
blocked_now = set()

def keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🔎 Find Stranger"), KeyboardButton(text="⏭ Next")],
            [KeyboardButton(text="🛑 Stop"), KeyboardButton(text="🚩 Report"), KeyboardButton(text="🚫 Block")],
            [KeyboardButton(text="🌐 Language"), KeyboardButton(text="👤 Gender preference")]
        ], resize_keyboard=True
    )

def ensure_user(uid):
    with closing(db()) as con:
        con.execute("INSERT OR IGNORE INTO users(user_id) VALUES(?)", (uid,))
        con.commit()

def get_pref(uid):
    with closing(db()) as con:
        row = con.execute("SELECT preference FROM users WHERE user_id=?", (uid,)).fetchone()
        return row[0] if row else "Anyone"

def is_blocked(a, b):
    with closing(db()) as con:
        return con.execute("SELECT 1 FROM blocks WHERE user_id=? AND blocked_id=?", (a,b)).fetchone() is not None

async def end_chat(uid, notify=True):
    waiting.discard(uid)
    other = partner.pop(uid, None)
    if other:
        partner.pop(other, None)
        if notify:
            try:
                await bot.send_message(other, "Your stranger has left the chat.", reply_markup=keyboard())
            except Exception:
                pass
    return other

async def find_match(uid):
    ensure_user(uid)
    waiting.discard(uid)
    candidates = [x for x in waiting if x != uid and x not in blocked_now
                  and not is_blocked(uid, x) and not is_blocked(x, uid)]
    random.shuffle(candidates)
    chosen = None
    for candidate in candidates:
        # Preferences are kept simple: Anyone matches everyone; gender filters can be extended.
        if get_pref(uid) == "Anyone" or get_pref(candidate) == "Anyone":
            chosen = candidate
            break
    if chosen is None:
        waiting.add(uid)
        await bot.send_message(uid, "🔎 Looking for someone... I'll connect you when a stranger is available.", reply_markup=keyboard())
        return
    waiting.discard(chosen)
    partner[uid] = chosen
    partner[chosen] = uid
    await bot.send_message(uid, "✅ Stranger connected! Say hello. Use Next or Stop whenever you want.", reply_markup=keyboard())
    await bot.send_message(chosen, "✅ Stranger connected! Say hello. Use Next or Stop whenever you want.", reply_markup=keyboard())

@dp.message(CommandStart())
async def start(message: Message):
    ensure_user(message.from_user.id)
    await message.answer(
        "Welcome to Secret Stranger 👋\n\nChat anonymously with a random person. "
        "Don't share personal details, passwords, phone numbers, or financial information. "
        "Be respectful. Use Report or Block if needed.\n\nTap Find Stranger to begin.",
        reply_markup=keyboard()
    )

@dp.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer("Find Stranger starts matching. Next skips. Stop ends the chat. Report flags the current partner. Block prevents future matching with that person.", reply_markup=keyboard())

@dp.message(F.text == "🔎 Find Stranger")
async def find_button(message: Message):
    await find_match(message.from_user.id)

@dp.message(F.text == "⏭ Next")
async def next_button(message: Message):
    uid = message.from_user.id
    await end_chat(uid)
    await find_match(uid)

@dp.message(F.text == "🛑 Stop")
async def stop_button(message: Message):
    await end_chat(message.from_user.id)
    await message.answer("Chat stopped. Tap Find Stranger whenever you're ready.", reply_markup=keyboard())

@dp.message(F.text == "🚩 Report")
async def report_button(message: Message):
    uid = message.from_user.id
    other = partner.get(uid)
    if not other:
        await message.answer("You're not currently chatting with anyone.")
        return
    with closing(db()) as con:
        con.execute("INSERT INTO reports(reporter, reported) VALUES(?,?)", (uid, other))
        con.commit()
    if ADMIN_ID:
        try:
            await bot.send_message(ADMIN_ID, f"New report: reporter user ID {uid}, reported user ID {other}.")
        except Exception:
            pass
    await end_chat(uid)
    await message.answer("Report submitted. Your chat has ended. Thank you for helping keep the community safer.")

@dp.message(F.text == "🚫 Block")
async def block_button(message: Message):
    uid = message.from_user.id
    other = partner.get(uid)
    if not other:
        await message.answer("You're not currently chatting with anyone.")
        return
    with closing(db()) as con:
        con.execute("INSERT OR IGNORE INTO blocks(user_id, blocked_id) VALUES(?,?)", (uid, other))
        con.commit()
    await end_chat(uid)
    await message.answer("This user is blocked from matching with you again.")

@dp.message(F.text == "🌐 Language")
async def language_button(message: Message):
    await message.answer("Language preference (currently saved for future localization): English, Kannada, Telugu, or Hindi. Send one of those words.")

@dp.message(F.text.in_({"English", "Kannada", "Telugu", "Hindi"}))
async def set_language(message: Message):
    with closing(db()) as con:
        con.execute("UPDATE users SET language=? WHERE user_id=?", (message.text, message.from_user.id))
        con.commit()
    await message.answer(f"Language preference set to {message.text}.")

@dp.message(F.text == "👤 Gender preference")
async def gender_button(message: Message):
    await message.answer("Choose a matching preference by sending: Anyone, Men, or Women.")

@dp.message(F.text.in_({"Anyone", "Men", "Women"}))
async def set_preference(message: Message):
    with closing(db()) as con:
        con.execute("UPDATE users SET preference=? WHERE user_id=?", (message.text, message.from_user.id))
        con.commit()
    await message.answer(f"Preference saved: {message.text}. Note: gender-based matching is not verified in this starter version.")

@dp.message()
async def relay_message(message: Message):
    uid = message.from_user.id
    other = partner.get(uid)
    if not other:
        await message.answer("You're not connected yet. Tap Find Stranger.")
        return
    try:
        await message.copy_to(chat_id=other)
    except TelegramBadRequest:
        await message.answer("Couldn't deliver that message. Your stranger may have left.")
        await end_chat(uid)

async def main():
    init_db()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
