# -*- coding: utf-8 -*-
"""
টেলিগ্রাম চ্যানেল পোস্ট লিমিট বট
চালানো:  python bot.py     (Python 3.8+, আলাদা কিছু ইনস্টল লাগবে না)
"""
import base64
import html
import http.client
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))


def load_env():
    """.env ফাইল থাকলে সেখান থেকে সেটিং পড়ে।"""
    path = os.path.join(HERE, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


load_env()

# সেটিং আসে .env ফাইল অথবা হোস্টিং এর Variables থেকে
BOT_TOKEN = os.environ.get("BOT_TOKEN", "8814957209:AAFZewfhHMMOXRVybQwhCeOz3ARSYs2EKq4").strip()
OWNER_ID = 7866585679  # Only this Telegram user can open the channel dashboard
ADMIN_LIMIT = 1          # প্রত্যেক অ্যাডমিন ২৪ ঘণ্টায় কয়টা পোস্ট করতে পারবে (0 দিলে একটাও না)
WINDOW = 24 * 60 * 60    # ২৪ ঘণ্টা (সেকেন্ডে)
REACTION = os.environ.get("REACTION") or "👍"   # ওনারের পোস্টে এই রিয়াকশন পড়বে
ADMIN_CACHE = 120        # অ্যাডমিন লিস্ট কত সেকেন্ড মনে রাখবে
DATA_DIR = os.environ.get("DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or HERE

BD_TIME = timezone(timedelta(hours=6))   # বাংলাদেশ সময়

os.makedirs(DATA_DIR, exist_ok=True)
db = sqlite3.connect(os.path.join(DATA_DIR, "bot_data.db"))
db.executescript("""
CREATE TABLE IF NOT EXISTS posts (
    chat_id INTEGER, user_id INTEGER, day TEXT, post_key TEXT, allowed INTEGER,
    PRIMARY KEY (chat_id, post_key));
CREATE TABLE IF NOT EXISTS started (user_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS channels (chat_id INTEGER PRIMARY KEY, title TEXT, owner_id INTEGER);
""")
# পুরনো ডাটাবেসে পোস্টের সময় ছিল না, তাই নতুন কলাম যোগ করা
if "ts" not in [c[1] for c in db.execute("PRAGMA table_info(posts)")]:
    db.execute("ALTER TABLE posts ADD COLUMN ts INTEGER")
    db.execute("UPDATE posts SET ts = CAST(strftime('%s', day, '-6 hours') AS INTEGER)")
    db.commit()
db.execute("CREATE INDEX IF NOT EXISTS posts_user ON posts (chat_id, user_id, ts)")

# ডিলিট, রিয়াকশন, মেসেজ পাঠানো আলাদা থ্রেডে হয়, যাতে পরের পোস্ট আটকে না থাকে
pool = ThreadPoolExecutor(max_workers=8)
local = threading.local()
admin_cache = {}   # chat_id -> (সময়, অ্যাডমিন লিস্ট)
bot_username = ""   # বট চালু হওয়ার সময় বসে
PAGE_SIZE = 8       # "আমার চ্যানেল" লিস্টে প্রতি পাতায় কয়টা


def connect():
    """টেলিগ্রামের সাথে নতুন কানেকশন (হোস্টিং এ প্রক্সি থাকলে সেটা দিয়ে)।"""
    proxy = urllib.request.getproxies().get("https")
    if not proxy or urllib.request.proxy_bypass("api.telegram.org"):
        return http.client.HTTPSConnection("api.telegram.org", timeout=70)
    p = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
    conn = http.client.HTTPSConnection(p.hostname, p.port or 80, timeout=70)
    headers = {}
    if p.username:
        login = "%s:%s" % (urllib.parse.unquote(p.username), urllib.parse.unquote(p.password or ""))
        headers["Proxy-Authorization"] = "Basic " + base64.b64encode(login.encode()).decode()
    conn.set_tunnel("api.telegram.org", 443, headers=headers)
    return conn


def api(method, **params):
    """টেলিগ্রাম Bot API কল। ব্যর্থ হলে None ফেরত দেয়।
    কানেকশন খোলা রেখে বারবার ব্যবহার করে, তাই অনেক ফাস্ট।"""
    body = json.dumps(params).encode()
    for attempt in range(3):
        conn = getattr(local, "conn", None)
        reused = conn is not None
        if not reused:
            conn = local.conn = connect()
        try:
            conn.request("POST", "/bot%s/%s" % (BOT_TOKEN, method), body,
                         {"Content-Type": "application/json"})
            data = json.loads(conn.getresponse().read())
        except Exception as e:
            conn.close()
            local.conn = None
            # পুরনো কানেকশন বন্ধ হয়ে গেলে সাথে সাথে নতুন কানেকশনে আবার চেষ্টা
            if reused and isinstance(e, (ConnectionError, http.client.BadStatusLine)):
                continue
            print("Network error", method, type(e).__name__)
            return None
        if data.get("ok"):
            return data["result"]
        wait = data.get("parameters", {}).get("retry_after")
        if wait and wait <= 30 and attempt < 2:
            time.sleep(wait)   # টেলিগ্রাম একটু থামতে বলেছে
            continue
        print("API error", method, data.get("description"))
        return None
    return None


def send(user_id, text):
    return api("sendMessage", chat_id=user_id, text=text) is not None


def full_name(user):
    return (user.get("first_name", "") + " " + user.get("last_name", "")).strip()


def find_author(post, admins):
    """কে পোস্ট করেছে বের করে। নিশ্চিত না হলে None (তখন কিছু ডিলিট হয় না)।"""
    sender = post.get("from")
    if sender and not sender.get("is_bot"):
        for a in admins:
            if a["user"]["id"] == sender["id"]:
                return a
    sign = post.get("author_signature")
    if not sign:
        return None
    matches = [a for a in admins
               if not a["user"].get("is_bot")
               and sign in (full_name(a["user"]), a.get("custom_title"))]
    return matches[0] if len(matches) == 1 else None


def get_admins(chat_id, fresh=False):
    """অ্যাডমিন লিস্ট। প্রতি পোস্টে টেলিগ্রামকে না জিজ্ঞেস করে কিছুক্ষণ মনে রাখে।"""
    cached = admin_cache.get(chat_id)
    if cached and not fresh and time.time() - cached[0] < ADMIN_CACHE:
        return cached[1]
    admins = api("getChatAdministrators", chat_id=chat_id)
    if admins is not None:
        admin_cache[chat_id] = (time.time(), admins)
        db.execute("UPDATE channels SET owner_id=? WHERE chat_id=?", (owner_id(admins), chat_id))
        db.commit()
    return admins


def owner_id(admins):
    return next((a["user"]["id"] for a in admins if a["status"] == "creator"), None)


def save_channel(chat_id, title):
    """যে চ্যানেলে বট অ্যাডমিন আছে সেটা মনে রাখে।"""
    row = db.execute("SELECT title, owner_id FROM channels WHERE chat_id=?", (chat_id,)).fetchone()
    if row and row[0] == title and row[1] is not None:
        return
    db.execute("INSERT OR IGNORE INTO channels (chat_id) VALUES (?)", (chat_id,))
    db.execute("UPDATE channels SET title=? WHERE chat_id=?", (title, chat_id))
    db.commit()
    admins = get_admins(chat_id, fresh=True)
    if admins is not None:
        db.execute("UPDATE channels SET owner_id=? WHERE chat_id=?", (owner_id(admins), chat_id))
        db.commit()


def forget_channel(chat_id):
    db.execute("DELETE FROM channels WHERE chat_id=?", (chat_id,))
    db.commit()
    admin_cache.pop(chat_id, None)


def import_old_channels():
    """আপডেটের আগে যেসব চ্যানেলে বট কাজ করছিল, সেগুলো লিস্টে তোলে।"""
    old = db.execute("SELECT DISTINCT chat_id FROM posts WHERE chat_id NOT IN "
                     "(SELECT chat_id FROM channels)").fetchall()
    for (chat_id,) in old:
        chat = api("getChat", chat_id=chat_id)
        if chat and chat.get("type") == "channel" and get_admins(chat_id, fresh=True):
            save_channel(chat_id, chat.get("title", "চ্যানেল"))


def react(chat_id, msg_id):
    api("setMessageReaction", chat_id=chat_id, message_id=msg_id,
        reaction=[{"type": "emoji", "emoji": REACTION}])


def remove_post(chat_id, msg_id, notice=None):
    """আগে পোস্ট ডিলিট, তারপর দরকার হলে মেসেজ।"""
    deleted = api("deleteMessage", chat_id=chat_id, message_id=msg_id) is not None
    if notice is None:
        return
    title, user, owner, next_time = notice
    result = "আপনার এই পোস্টটি ডিলিট করা হয়েছে।" if deleted else "পোস্টটি ডিলিট করা যায়নি।"
    if next_time:
        rule = ("২৪ ঘণ্টায় %dটির বেশি পোস্ট করা যাবে না। %s\n"
                "আবার পোস্ট করতে পারবেন: %s (বাংলাদেশ সময়)" % (
                    ADMIN_LIMIT, result,
                    datetime.fromtimestamp(next_time, BD_TIME).strftime("%d/%m/%Y %I:%M %p")))
    else:
        rule = "এই চ্যানেলে অ্যাডমিনরা পোস্ট করতে পারবেন না। " + result
    notified = send(user["id"], "🚫 %s\n\n%s" % (title, rule))
    if owner and (not notified or not deleted):
        note = "⚠️ %s: %s লিমিট পার করেছেন।" % (title, full_name(user))
        if not deleted:
            note += "\nডিলিট হয়নি, বটের Delete Messages পারমিশন দেখুন।"
        if not notified:
            note += "\nতাকে মেসেজ পাঠানো যায়নি, তাকে বটে /start দিতে বলুন।"
        send(owner["user"]["id"], note)


def handle_post(post):
    chat_id = post["chat"]["id"]
    title = post["chat"].get("title", "চ্যানেল")
    msg_id = post["message_id"]
    save_channel(chat_id, title)

    # "X পিন করেছে", নাম বদল ইত্যাদি পোস্ট হিসেবে গোনা হবে না
    content = ("text", "photo", "video", "document", "audio", "voice", "animation",
               "video_note", "sticker", "poll", "location", "contact", "venue",
               "paid_media", "story", "dice", "game", "checklist", "rich_message")
    if not any(k in post for k in content):
        return

    # অ্যালবাম (একসাথে কয়েকটা ছবি) = ১টা পোস্ট
    key = "g%s" % post["media_group_id"] if "media_group_id" in post else "m%d" % msg_id
    row = db.execute("SELECT allowed FROM posts WHERE chat_id=? AND post_key=?",
                     (chat_id, key)).fetchone()
    if row is not None:
        if not row[0]:
            pool.submit(remove_post, chat_id, msg_id)  # অ্যালবামের বাকি ছবি
        return

    admins = get_admins(chat_id)
    if admins is None:
        return
    author = find_author(post, admins)
    if author is None:   # নতুন অ্যাডমিন বা নাম বদল হতে পারে, লিস্ট আবার আনা
        admins = get_admins(chat_id, fresh=True) or admins
        author = find_author(post, admins)
    owner = next((a for a in admins if a["status"] == "creator"), None)

    if author is None:
        print("Author unknown:", post.get("author_signature"), "| message", msg_id)
        if owner:
            pool.submit(send, owner["user"]["id"],
                        "⚠️ %s: একটা পোস্ট কে করেছে বুঝতে পারিনি, তাই গোনা হয়নি।\n"
                        "Sign Messages আর Show Authors' Profiles চালু আছে কিনা দেখুন।" % title)
        return

    user = author["user"]
    uid = user["id"]
    is_owner = author["status"] == "creator"
    now = post["date"]
    day = datetime.fromtimestamp(now, BD_TIME).strftime("%Y-%m-%d")

    # গত ২৪ ঘণ্টায় এই অ্যাডমিনের যে পোস্টগুলো রাখা হয়েছে
    recent = [] if is_owner else [r[0] for r in db.execute(
        "SELECT ts FROM posts WHERE chat_id=? AND user_id=? AND allowed=1 AND ts>? ORDER BY ts",
        (chat_id, uid, now - WINDOW))]
    allowed = is_owner or len(recent) < ADMIN_LIMIT
    db.execute("INSERT INTO posts (chat_id, user_id, day, post_key, allowed, ts) "
               "VALUES (?,?,?,?,?,?)", (chat_id, uid, day, key, int(allowed), now))
    db.commit()

    if is_owner:
        pool.submit(react, chat_id, msg_id)   # রিয়াকশন শুধু ওনারের পোস্টে
    elif not allowed:
        next_time = recent[-ADMIN_LIMIT] + WINDOW if ADMIN_LIMIT > 0 else None
        pool.submit(remove_post, chat_id, msg_id, (title, user, owner, next_time))


def button(text, data):
    return {"text": text, "callback_data": data}


def home_screen():
    text = ("✨🌟 <b>স্বাগতম! আপনার চ্যানেলের স্মার্ট পাহারাদার হাজির</b> 🤖🛡️🔥\n\n"
            "✅ বট চালু আছে 🟢\n"
            "⏳ অ্যাডমিন লিমিট: ২৪ ঘণ্টায় <b>%dটি</b> পোস্ট 📝\n"
            "👑 ওনার: যত খুশি পোস্ট 🚀💎\n"
            "🚫 লিমিট পার হলে পোস্ট ডিলিট, আর এখানে মেসেজ পাবেন 📩\n\n"
            "👇 নিচের বাটন থেকে শুরু করুন 🎯🎉" % ADMIN_LIMIT)
    add_url = "https://t.me/%s?startchannel&admin=delete_messages" % bot_username
    keyboard = [[{"text": "✚ Aᴅᴅ Tᴏ Cʜᴀɴɴᴇʟ", "url": add_url}]]
    return text, keyboard


def owner_home_screen(uid):
    screen = home_screen()
    if uid == OWNER_ID:
        screen[1].append([button("📢 আমার চ্যানেলগুলো 📋", "list:0")])
    return screen



def my_channels(uid):
    """Return every stored channel where this bot is still an administrator."""
    if uid != OWNER_ID:
        return []
    found = []
    rows = db.execute("SELECT chat_id, title FROM channels ORDER BY title").fetchall()
    for chat_id, title in rows:
        admins = get_admins(chat_id, fresh=True)
        if admins is None:
            forget_channel(chat_id)
            continue
        bot_admin = next((a for a in admins if a.get("user", {}).get("is_bot")), None)
        if bot_admin:
            found.append((chat_id, title, bot_admin))
    return found


def permission_summary(bot_admin):
    permissions = [
        ("Post messages", "can_post_messages"),
        ("Edit messages", "can_edit_messages"),
        ("Delete messages", "can_delete_messages"),
        ("Invite users", "can_invite_users"),
        ("Manage chat", "can_manage_chat"),
        ("Manage video chats", "can_manage_video_chats"),
        ("Pin messages", "can_pin_messages"),
        ("Change channel info", "can_change_info"),
        ("Add/change admins", "can_promote_members"),
        ("Post anonymously", "is_anonymous"),
    ]
    return "\n".join(("✅ " if bot_admin.get(key, False) else "❌ ") + label
                     for label, key in permissions)


def channel_info_screen(uid, chat_id):
    if uid != OWNER_ID:
        return ("⛔ এই তথ্য দেখার অনুমতি নেই।", [[button("🏠 হোম", "home")]])
    row = db.execute("SELECT title FROM channels WHERE chat_id=?", (chat_id,)).fetchone()
    admins = get_admins(chat_id, fresh=True) if row else None
    bot_admin = next((a for a in admins or [] if a.get("user", {}).get("is_bot")), None)
    if not row or not bot_admin:
        forget_channel(chat_id)
        return ("⚠️ চ্যানেলটি পাওয়া যাচ্ছে না অথবা বট আর অ্যাডমিন নেই।",
                [[button("🔄 রিফ্রেশ", "list:0")], [button("🏠 হোম", "home")]])
    text = ("📣 <b>%s</b>\n\n🤖 বটের স্ট্যাটাস: <b>%s</b>\n"
            "🛡️ বটের পারমিশনসমূহ:\n%s\n\n"
            "⚙️ <b>এই বটের চালু কাজ</b>:\n"
            "• সাধারণ অ্যাডমিন: ২৪ ঘণ্টায় %dটি পোস্ট\n"
            "• চ্যানেলের Creator: আনলিমিটেড পোস্ট\n"
            "• লিমিট পার হলে পোস্ট ডিলিটের চেষ্টা\n"
            "• Creator-এর পোস্টে %s রিয়াকশন\n" %
            (html.escape(row[0]), html.escape(bot_admin.get("status", "unknown")),
             permission_summary(bot_admin), ADMIN_LIMIT, html.escape(REACTION)))
    return text, [[button("🗑️ এই চ্যানেল থেকে বট সরান", "ask:%d" % chat_id)],
                  [button("🔙 চ্যানেল তালিকা", "list:0")]]


def list_screen(uid, page=0):
    if uid != OWNER_ID:
        return ("⛔ এই ড্যাশবোর্ড শুধু বট ওনারের জন্য।",
                [[button("🏠 হোম", "home")]])
    channels = my_channels(uid)
    if not channels:
        text = ("📭 <b>বট অ্যাডমিন থাকা কোনো চ্যানেল পাওয়া যায়নি</b> 🥲\n\n"
                "➕ বটকে চ্যানেলে অ্যাডমিন করুন।\n"
                "ℹ️ বট অ্যাডমিন হওয়ার পর কোনো পোস্ট বা membership update এলে তালিকায় যুক্ত হবে।")
        return text, [[button("🔄 রিফ্রেশ", "list:0")], [button("🏠 হোম", "home")]]
    pages = (len(channels) + PAGE_SIZE - 1) // PAGE_SIZE
    page = max(0, min(page, pages - 1))
    first = page * PAGE_SIZE
    lines = ["📢✨ <b>বট অ্যাডমিন থাকা চ্যানেলগুলো</b> ✨📢",
             "🤖 বট অ্যাডমিন আছে: <b>%dটি</b> চ্যানেলে 🔥\n" % len(channels)]
    keyboard = []
    for n, (chat_id, title, bot_admin) in enumerate(channels[first:first + PAGE_SIZE], first + 1):
        lines.append("%d. 📣 %s — 🤖 অ্যাডমিন ✅" % (n, html.escape(title)))
        keyboard.append([button("🔎 %d. %s — পারমিশন দেখুন" % (n, title[:24]), "info:%d" % chat_id)])
    nav = []
    if page > 0:
        nav.append(button("⬅️ আগের", "list:%d" % (page - 1)))
    if page < pages - 1:
        nav.append(button("পরের ➡️", "list:%d" % (page + 1)))
    if nav:
        keyboard.append(nav)
    keyboard.append([button("🔄 রিফ্রেশ", "list:%d" % page), button("🏠 হোম", "home")])
    return "\n".join(lines), keyboard


def show(uid, screen, msg_id=None):
    """নতুন মেসেজ পাঠায়, বা বাটন চাপলে আগের মেসেজটাই বদলায়।"""
    text, keyboard = screen
    params = {"chat_id": uid, "text": text, "parse_mode": "HTML",
              "reply_markup": {"inline_keyboard": keyboard}}
    if msg_id is None:
        api("sendMessage", **params)
    else:
        api("editMessageText", message_id=msg_id, **params)


def handle_callback(query):
    """ইনলাইন বাটনে চাপ পড়লে।"""
    uid = query["from"]["id"]
    msg = query.get("message") or {}
    action, _, value = query.get("data", "").partition(":")
    answer = {"callback_query_id": query["id"]}
    if msg.get("chat", {}).get("type") != "private":
        api("answerCallbackQuery", **answer)
        return
    screen = None
    if action in ("list", "info", "ask", "leave") and uid != OWNER_ID:
        answer.update(text="⛔ এই বাটন শুধু বট ওনার ব্যবহার করতে পারবেন।", show_alert=True)
    elif action == "home":
        screen = owner_home_screen(uid)
    elif action == "list":
        screen = list_screen(uid, int(value))
    elif action == "info":
        screen = channel_info_screen(uid, int(value))
    elif action in ("ask", "leave"):
        chat_id = int(value)
        row = db.execute("SELECT title FROM channels WHERE chat_id=?", (chat_id,)).fetchone()
        # Only the configured bot owner can manage tracked channels.
        admins = get_admins(chat_id, fresh=True) if row else None
        bot_admin = next((a for a in admins or [] if a.get("user", {}).get("is_bot")), None)
        if uid != OWNER_ID or not row or not bot_admin:
            answer.update(text="⚠️ চ্যানেলটি পাওয়া যায়নি বা অনুমতি নেই।", show_alert=True)
            screen = list_screen(uid)
        elif action == "ask":
            screen = ("⚠️ <b>আপনি কি নিশ্চিত?</b> 🤔\n\n📣 %s\n\n"
                      "🗑️ বট এই চ্যানেল থেকে বের হয়ে যাবে, আর ওখানে কাজ করবে না ❌" % html.escape(row[0]),
                      [[button("✅ হ্যাঁ, ডিলিট করুন", "leave:%d" % chat_id)],
                       [button("🔙 না, ফিরে যান", "list:0")]])
        elif api("leaveChat", chat_id=chat_id) is not None:
            forget_channel(chat_id)
            answer.update(text="✅ বট ওই চ্যানেল থেকে সরে গেছে 👋", show_alert=True)
            screen = list_screen(uid)
        else:
            answer.update(text="❌ সরানো যায়নি, একটু পরে আবার চেষ্টা করুন।", show_alert=True)
    api("answerCallbackQuery", **answer)
    if screen:
        show(uid, screen, msg.get("message_id"))


def handle_member(update):
    """বটকে কোনো চ্যানেলে অ্যাডমিন করা বা সরানো হলে।"""
    chat = update["chat"]
    if chat.get("type") != "channel":
        return
    if update["new_chat_member"]["status"] == "administrator":
        save_channel(chat["id"], chat.get("title", "চ্যানেল"))
    else:
        forget_channel(chat["id"])


def handle_private(msg):
    if msg.get("chat", {}).get("type") != "private":
        return
    uid = msg["chat"]["id"]
    db.execute("INSERT OR IGNORE INTO started VALUES (?)", (uid,))
    db.commit()
    show(uid, owner_home_screen(uid))


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    do_HEAD = lambda self: (self.send_response(200), self.end_headers())

    def log_message(self, *args):
        pass


def start_web(port):
    """কিছু হোস্টিং পোর্ট না পেলে বট বন্ধ করে দেয়, তাই ছোট একটা ওয়েব সার্ভার।"""
    server = ThreadingHTTPServer(("0.0.0.0", port), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN নেই। .env ফাইলে বা হোস্টিং এর Variables এ বসান।")
    if os.environ.get("PORT"):
        start_web(int(os.environ["PORT"]))
    me = api("getMe")
    while not me:
        print("টোকেন বা ইন্টারনেট দেখুন। ১০ সেকেন্ড পর আবার চেষ্টা...")
        time.sleep(10)
        me = api("getMe")
    api("deleteWebhook")
    global bot_username
    bot_username = me["username"]
    import_old_channels()
    print("Bot running: @" + me["username"])
    offset = 0
    while True:
        updates = api("getUpdates", offset=offset, timeout=50,
                      allowed_updates=["message", "channel_post",
                                       "callback_query", "my_chat_member"])
        if updates is None:
            time.sleep(5)
            continue
        for u in updates:
            offset = u["update_id"] + 1
            try:
                if "channel_post" in u:
                    handle_post(u["channel_post"])
                elif "message" in u:
                    handle_private(u["message"])
                elif "callback_query" in u:
                    handle_callback(u["callback_query"])
                elif "my_chat_member" in u:
                    handle_member(u["my_chat_member"])
            except Exception as e:
                print("Error:", repr(e))


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace", line_buffering=True)

if __name__ == "__main__":
    main()
