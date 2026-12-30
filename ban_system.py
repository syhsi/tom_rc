"""ওনার-অনলি ব্যান সিস্টেম (python-telegram-bot v20+)

/banlist @username  -> ২ দিনের জন্য ব্যান
/banlist            -> ব্যান লিস্ট
/unban @username    -> আনব্যান
"""
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone

from telegram import BotCommand, BotCommandScopeChat, Update
from telegram.ext import (ApplicationHandlerStop, CommandHandler, ContextTypes,
                          TypeHandler)

BAN_SECONDS = 2 * 24 * 60 * 60
DB_PATH = os.getenv("BAN_DB", "bans.db")
BD_TIME = timezone(timedelta(hours=6))
_menu_done = False


def owner_id() -> int:
    return int(os.environ["OWNER_ID"])  # .env থেকে আসবে


def _run(sql, args=()):
    with closing(sqlite3.connect(DB_PATH)) as con, con:
        return con.execute(sql, args).fetchall()


def init_db():
    _run("CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, user_id INTEGER)")
    _run("CREATE TABLE IF NOT EXISTS bans "
         "(username TEXT PRIMARY KEY, user_id INTEGER, until INTEGER)")


def clean(name: str):
    name = name.strip()
    name = re.sub(r"^(https?://)?t\.me/", "", name).lstrip("@").lower()
    return name if re.fullmatch(r"[a-z0-9_]{4,32}", name) else None


def ban(username: str) -> int:
    until = int(time.time()) + BAN_SECONDS
    row = _run("SELECT user_id FROM users WHERE username=?", (username,))
    uid = row[0][0] if row else None
    _run("INSERT OR REPLACE INTO bans VALUES (?,?,?)", (username, uid, until))
    return until


def unban(username: str) -> bool:
    found = _run("SELECT 1 FROM bans WHERE username=? AND until>?",
                 (username, int(time.time())))
    _run("DELETE FROM bans WHERE username=?", (username,))
    return bool(found)


def active_bans():
    _run("DELETE FROM bans WHERE until<=?", (int(time.time()),))
    return _run("SELECT username, until FROM bans ORDER BY until")


def banned_until(user_id: int, username):
    """ব্যান থাকলে শেষ হওয়ার সময়, না থাকলে None"""
    name = (username or "").lower()
    if name:
        _run("DELETE FROM users WHERE user_id=?", (user_id,))
        _run("INSERT OR REPLACE INTO users VALUES (?,?)", (name, user_id))
    # আইডি জানা থাকলে আইডি দিয়ে মেলে, তাই ইউজারনেম বদলালেও ব্যান থাকবে
    row = _run("SELECT username, user_id, until FROM bans WHERE until>? AND "
               "(user_id=? OR (user_id IS NULL AND username=?))",
               (int(time.time()), user_id, name))
    if not row:
        return None
    if row[0][1] is None:
        _run("UPDATE bans SET user_id=? WHERE username=?", (user_id, row[0][0]))
    return row[0][2]


def fmt(ts: int) -> str:
    return datetime.fromtimestamp(ts, BD_TIME).strftime("%d-%m-%Y %I:%M %p")


async def _show_owner_menu(context: ContextTypes.DEFAULT_TYPE):
    """শুধু ওনারের কমান্ড মেনুতে ব্যান কমান্ড দেখাবে"""
    global _menu_done
    if _menu_done:
        return
    existing = [c for c in await context.bot.get_my_commands()
                if c.command not in ("banlist", "unban")]
    await context.bot.set_my_commands(
        existing + [BotCommand("banlist", "ব্যান করুন / ব্যান লিস্ট"),
                    BotCommand("unban", "আনব্যান করুন")],
        scope=BotCommandScopeChat(owner_id()),
    )
    _menu_done = True


async def guard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """অন্য সব হ্যান্ডলারের আগে চলে, ব্যান করা ইউজারকে আটকায়"""
    user, chat = update.effective_user, update.effective_chat
    if not user or not chat or chat.type != "private":
        return
    if user.id == owner_id():
        await _show_owner_menu(context)
        return
    until = banned_until(user.id, user.username)
    if until is None:
        return
    text = f"⛔ আপনি ব্যান আছেন। {fmt(until)} পর্যন্ত কোনো পোস্ট করতে পারবেন না।"
    if update.callback_query:
        await update.callback_query.answer(text, show_alert=True)
    elif update.effective_message:
        await update.effective_message.reply_text(text)
    raise ApplicationHandlerStop


async def banlist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != owner_id():
        return  # অন্য কেউ দিলে বট কিছুই বলবে না
    msg = update.effective_message
    if not context.args:
        rows = active_bans()
        text = "\n".join(f"• @{u} — {fmt(t)} পর্যন্ত" for u, t in rows)
        await msg.reply_text(f"🚫 ব্যান লিস্ট:\n{text}" if rows else "ব্যান লিস্ট খালি।")
        return
    name = clean(context.args[0])
    if not name:
        await msg.reply_text("সঠিক ইউজারনেম দিন। যেমন: /banlist @username")
        return
    until = ban(name)
    await msg.reply_text(f"✅ @{name} ২ দিনের জন্য ব্যান হলো ({fmt(until)} পর্যন্ত)।")


async def unban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != owner_id():
        return
    name = clean(context.args[0]) if context.args else None
    if not name:
        text = "এভাবে লিখুন: /unban @username"
    elif unban(name):
        text = f"✅ @{name} আনব্যান হয়েছে।"
    else:
        text = f"@{name} ব্যান লিস্টে নেই।"
    await update.effective_message.reply_text(text)


def _final(handler):
    async def run(update, context):
        await handler(update, context)
        raise ApplicationHandlerStop  # কমান্ডটা যেন পোস্ট হিসেবে না যায়
    return run


def setup_ban_system(app):
    owner_id()  # OWNER_ID না থাকলে শুরুতেই এরর দেবে
    init_db()
    app.add_handler(TypeHandler(Update, guard), group=-2)
    app.add_handler(CommandHandler("banlist", _final(banlist_cmd)), group=-1)
    app.add_handler(CommandHandler("unban", _final(unban_cmd)), group=-1)
