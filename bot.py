import os, re, json, html, time, secrets, subprocess, asyncio, threading, urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from telegram import (
    Update, InlineKeyboardButton as _IKB, InlineKeyboardMarkup as IKM, LabeledPrice,
    ReplyKeyboardMarkup, KeyboardButton as _KB, BotCommand, BotCommandScopeChat,
)
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler,
    PreCheckoutQueryHandler, ConversationHandler, ContextTypes, filters,
    ApplicationHandlerStop, TypeHandler,
)

TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ALLOWED_USER_ID"])   # অ্যাডমিন = আপনার Telegram ID
OWNER, NAME = os.environ.get("GITHUB_REPOSITORY", "user/repo").split("/")
BASE = os.environ.get("SITE_BASE") or f"https://{OWNER}.github.io/{NAME}"
SHORTEN = os.environ.get("SHORTEN") or "own"   # own = নিজের শর্ট লিংক, ext = is.gd/tinyurl, 0 = বন্ধ
RUN_MINUTES = min(int(os.environ.get("RUN_MINUTES") or 240), 340)
ADMIN_USERNAME = (os.environ.get("ADMIN_USERNAME") or "@md_sujon_420").strip()

# ---- প্ল্যান ----
PUBLIC_DAILY = int(os.environ.get("PUBLIC_DAILY") or 1)   # সবার জন্য ফ্রি: দিনে কয়টা লিংক
FREE_DAILY = int(os.environ.get("FREE_DAILY") or 5)       # ট্রায়ালে দিনে কয়টা
FREE_LINKS = int(os.environ.get("FREE_LINKS") or 1)       # ট্রায়ালে কয়টা লিংক সেভ
FREE_DAYS = int(os.environ.get("FREE_DAYS") or 7)         # ট্রায়াল কত দিনের
STARS_15 = int(os.environ.get("STARS_15D") or 75)         # প্রায় $1
STARS_30 = int(os.environ.get("STARS_30D") or 150)        # প্রায় $2
PLANS = {15: ("১৫ দিন", 1, STARS_15), 30: ("১ মাস", 2, STARS_30)}
PLAN_EN = {15: "15 Days", 30: "1 Month"}
ICON = {15: "💎", 30: "👑"}
DOLLAR_RATE = float(os.environ.get("DOLLAR_RATE") or 127)   # ১ ডলার = ১২৭ টাকা

# ---- পেমেন্ট তথ্য (GitHub Secrets) ----
BKASH = (os.environ.get("BKASH_NUMBER") or "").strip()
NAGAD = (os.environ.get("NAGAD_NUMBER") or "").strip()
BINANCE_ID = (os.environ.get("BINANCE_PAY_ID") or "").strip()
_ch = (os.environ.get("PAY_CHANNEL_ID") or "").strip()      # ইনভয়েস চ্যানেলের ID (বট অ্যাডমিন হতে হবে)
if _ch.lstrip("-").isdigit():
    PAY_CHANNEL = int(_ch)
    if PAY_CHANNEL > 0:                       # -100 ছাড়া দিলে নিজে যোগ করে নেয়
        PAY_CHANNEL = int("-100" + _ch)
else:
    PAY_CHANNEL = _ch or None                 # @channelusername হলেও চলবে
BOT_NAME = "Link+photo=post"
METHODS = {
    "bkash": ("📱 bKash", BKASH),
    "nagad": ("📱 Nagad", NAGAD),
    "binance": ("🟡 Binance Pay", BINANCE_ID),
}

DOCS = Path("docs")
DATA = Path("data")
for d in (DOCS / "p", DOCS / "img", DOCS / "go", DATA):
    d.mkdir(parents=True, exist_ok=True)
(DOCS / ".nojekyll").touch()
LINKS_FILE = DATA / "links.json"
USERS_FILE = DATA / "users.json"
USAGE_FILE = DATA / "usage.json"
INVOICES_FILE = DATA / "invoices.json"
MEMBERS_FILE = DATA / "members.json"
TITLES_FILE = DATA / "titles.json"
for f_, init in ((LINKS_FILE, "{}"), (USAGE_FILE, "{}"), (INVOICES_FILE, '{"done": {}}'), (MEMBERS_FILE, "{}"), (TITLES_FILE, "{}"),
                  (USERS_FILE, '{"users": [], "premium": {}, "paused": {}, "plan": {}}')):
    if not f_.exists():
        f_.write_text(init, encoding="utf-8")

# ---- অ্যাডমিন বদলাতে পারে এমন সেটিংস (ডলার রেট, প্যাকেজ দাম) ----
SETTINGS_FILE = DATA / "settings.json"
SETTINGS_DEFAULT = {"rate": DOLLAR_RATE, "p15": 1, "p30": 2, "spu": STARS_15}   # spu = ১ ডলারে কত Stars
LIMITS = {"rate": (1, 10000), "p15": (0.1, 1000), "p30": (0.1, 1000), "spu": (1, 10000)}
STEPS = {"rate": 1, "p15": 0.5, "p30": 0.5, "spu": 5}


def _num(x):
    x = round(float(x), 2)
    return int(x) if x == int(x) else x


def load_settings():
    try:
        d = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    return {**SETTINGS_DEFAULT, **d}


def apply_settings():
    """সেটিংস অনুযায়ী ডলার রেট ও প্যাকেজের দাম/Stars আপডেট করে।"""
    global DOLLAR_RATE
    st = load_settings()
    DOLLAR_RATE = float(st["rate"])
    for days, key in ((15, "p15"), (30, "p30")):
        price = _num(st[key])
        PLANS[days] = (PLANS[days][0], price, max(1, int(price * float(st["spu"]) + 0.5)))
    return st


def set_setting(key, value):
    lo, hi = LIMITS[key]
    value = _num(value)
    if not lo <= value <= hi:
        raise ValueError(f"মান {lo} থেকে {hi}-এর মধ্যে হতে হবে")
    st = load_settings()
    st[key] = value
    SETTINGS_FILE.write_text(json.dumps(st), encoding="utf-8")
    apply_settings()
    return value


apply_settings()

WAIT_PHOTO, WAIT_TITLE, WAIT_LINK, ADD_TITLE, ADD_URL = range(5)
BULK = 5
BULK_MAX = int(os.environ.get("BULK_MAX") or 30)                 # একবারে সর্বোচ্চ কয়টা
BULK_TITLES = ["Watch Now", "Tap to Watch", "Watch the Video", "See It Here", "Click to Watch"]

PAGE = """<!doctype html><html lang="bn"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<meta property="og:type" content="website">
<meta property="og:title" content="{title}">
<meta name="twitter:title" content="{title}">
<meta property="og:site_name" content="&#10240;">
{desc_meta}
<meta property="og:image" content="{image}">
<meta name="twitter:card" content="summary_large_image">
<link rel="canonical" href="{page_url}">
<meta property="og:url" content="{page_url}">
<script>location.replace({dest_js});</script>
</head><body style="margin:0;text-align:center">
<a href="{dest}"><img src="{image}" style="max-width:100%"></a>
</body></html>"""

GO_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="robots" content="noindex">
<meta http-equiv="refresh" content="0;url={dest}">
<script>location.replace({dest_js});</script>
</head><body><a href="{dest}">Continue</a></body></html>"""


# ================= রঙিন বাটন ও ইফেক্ট (শুধু চেহারা, কাজ বদলায় না) =================
UI_COLORS = (os.environ.get("UI_COLORS") or "1") != "0"        # 0 দিলে রঙ ও ইফেক্ট বন্ধ
EFFECT_PARTY = "5046509860389126442"                            # 🎉 কনফেটি ইফেক্ট (প্রাইভেট চ্যাটে)
EFFECT_FIRE = "5104841245755180586"                             # 🔥
EFFECT_HEART = "5159385139981059251"                            # ❤️
EFFECT_LIKE = "5107584321108051014"                             # 👍
UI_ANIM = (os.environ.get("UI_ANIM") or "1") != "0"             # 0 দিলে হাতুড়ি/জোড়া লাগার অ্যানিমেশন বন্ধ
ANIM_STEP = float(os.environ.get("ANIM_STEP") or 0.9)           # প্রতি ফ্রেম কত সেকেন্ড
ANIM_MIN = float(os.environ.get("ANIM_MIN") or 2.4)             # অন্তত কত সেকেন্ড অ্যানিমেশন দেখাবে
KB_VERSION = "ui2"                                              # কীবোর্ডের চেহারা বদলালে এটা বদলান

_NEUTRAL = ("Cancel", "Back", "Close", "Prev", "Next", "Panel", "Reset")
_SUCCESS = ("Unblock", "Restore", "Approve", "Done", "Send to All", "Add", "Trial", "Pay with", "Save Link", "Support", "Continue")
_DANGER = ("Reject", "Block", "Delete", "Clear", "Stop", "Remove", "Suspend")
_PRIMARY = ("New Link", "Premium", "Open Link", "Bulk", "Days", "Month", "bKash", "Nagad", "Binance", "Random",
            "Prices", "Users", "Stats", "Broadcast", "Invoice", "Find", "My Links", "Custom Title", "My ID",
            "Title Bank", "Help", "Skip", "Show All", "Choose", "Shuffle", "My Plan",
            "Headline", "Description", "Play", "Badge", "Scrubber", "Duration", "Corner", "Size", "Preview")
_NO_STYLE_CB = ("pick:", "bk:pick:", "a:u:", "ti:p:")           # নাম-ওয়ালা বাটনে রঙ নয়


def _style(text, cb):
    if cb and cb.startswith(_NO_STYLE_CB):
        return None
    if any(k in text for k in _NEUTRAL):
        return None
    if any(k in text for k in _SUCCESS):
        return "success"
    if any(k in text for k in _DANGER):
        return "danger"
    if any(k in text for k in _PRIMARY):
        return "primary"
    return None


def IKB(text, *a, **k):
    """ইনলাইন বাটন: লেখা দেখে নিজে রঙ বসায় (সবুজ = ভালো কাজ, লাল = মোছা/বন্ধ, নীল = মূল কাজ)।"""
    st = _style(text, k.get("callback_data")) if UI_COLORS else None
    if st:
        try:
            return _IKB(text, *a, api_kwargs={"style": st}, **k)
        except Exception:
            pass
    return _IKB(text, *a, **k)


def KB(text, style=None):
    """নিচের কীবোর্ডের বাটন।"""
    if UI_COLORS and style:
        try:
            return _KB(text, api_kwargs={"style": style})
        except Exception:
            pass
    return text


# ================= মেসেজ ডিজাইন (বক্স) =================
LINE = "━" * 16


def h(x):
    return html.escape(str(x), quote=False)


def code(x):
    """ট্যাপ করলেই কপি হয় (Telegram-এর monospace)।"""
    return f"<code>{h(x)}</code>"


def box(title, *lines):
    body = "\n".join(("┃ " + ln) if ln else "┃" for ln in lines)
    return f"┏{LINE}┓\n┃ <b>{h(title)}</b>\n┣{LINE}┫\n{body}\n┗{LINE}┛"


async def say(msg, title, *lines, kb=None, effect=False):
    kw = dict(parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    text = box(title, *lines)
    if effect and UI_COLORS:                       # 🎉 ইফেক্ট (না চললে সাধারণ মেসেজ)
        try:
            return await msg.reply_text(text, message_effect_id=effect if isinstance(effect, str) else EFFECT_PARTY, **kw)
        except Exception:
            pass
    return await msg.reply_text(text, **kw)


async def notify(ctx, uid, title, *lines, effect=False):
    if effect and UI_COLORS:
        try:
            await ctx.bot.send_message(uid, box(title, *lines), parse_mode="HTML",
                                       message_effect_id=effect if isinstance(effect, str) else EFFECT_PARTY)
            return
        except Exception:
            pass
    try:
        await ctx.bot.send_message(uid, box(title, *lines), parse_mode="HTML")
    except Exception:
        pass


# ছবি ভাঙা ও লিংক জোড়া লাগার মজার ফ্রেম (ফ্রেম, ক্যাপশন)
SMASH_FRAMES = [
    ("🖼️　　　　　🔨", "ছবি রেডি..."),
    ("🖼️　　　🔨", "হাতুড়ি আসছে..."),
    ("🖼️　🔨", "মারার জন্য তৈরি..."),
    ("💥💥💥", "ধপাস! ভাঙছে..."),
    ("🧩🧩🧩", "টুকরো টুকরো হয়ে গেল..."),
    ("🧩🧩🔗", "টুকরো থেকে লিংক হচ্ছে..."),
    ("🔗✨🔗", "লিংক হয়ে গেল!"),
]
JOIN_FRAMES = [
    ("🔗　　　　　🔗", "দুটো লিংক আলাদা..."),
    ("🔗　　　🔗", "কাছে আসছে..."),
    ("🔗　🔗", "প্রায় ছুঁয়ে ফেলেছে..."),
    ("🔥🔗🔗🔥", "ঝালাই হচ্ছে..."),
    ("⛓️✨", "জোড়া লেগে গেছে!"),
]


class Progress:
    """লোডিং বার + মজার অ্যানিমেশন: একটা মেসেজই বারবার বদলায়, শেষে ফলাফলে বদলে যায়।"""

    def __init__(self, msg, title, frames=None):
        self.msg, self.title, self.m = msg, title, None
        self.frames = frames if (frames and UI_ANIM) else None
        self.i, self.pct, self.text, self.task, self.t0 = 0, 0, "", None, 0.0

    def _lines(self):
        k = max(0, min(10, self.pct // 10))
        out = []
        if self.frames:
            vis, cap = self.frames[self.i % len(self.frames)]
            out += [vis, f"<i>{cap}</i>", ""]
        out += ["🟩" * k + "⬜" * (10 - k) + f" {self.pct}%", self.text]
        return out

    async def _draw(self):
        try:
            await self.m.edit_text(box(self.title, *self._lines()), parse_mode="HTML")
        except Exception:
            pass

    async def _loop(self):
        try:
            while True:
                await asyncio.sleep(ANIM_STEP)
                self.i += 1
                await self._draw()
        except asyncio.CancelledError:
            pass

    def _begin_loop(self):
        if self.frames and not self.task and self.m:
            self.task = asyncio.create_task(self._loop())

    async def start(self, n, text):
        self.pct, self.text, self.t0 = n * 20, text, time.time()
        self.m = await say(self.msg, self.title, *self._lines())
        self._begin_loop()

    async def update(self, n, text):
        await self.update_pct(n * 20, text)

    async def update_pct(self, pct, text):
        self.pct, self.text = pct, text
        if not self.frames:                 # অ্যানিমেশন থাকলে লুপই আঁকে
            await self._draw()

    def set_frames(self, frames):
        if UI_ANIM:
            self.frames, self.i = frames, 0
            self._begin_loop()

    async def finish(self, title, *lines, kb=None, fast=False):
        if self.frames and not fast:        # অন্তত কিছুক্ষণ অ্যানিমেশন চোখে পড়ুক
            wait = ANIM_MIN - (time.time() - self.t0)
            if wait > 0:
                await asyncio.sleep(wait)
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except BaseException:
                pass
            self.task = None
        try:
            await self.m.edit_text(box(title, *lines), parse_mode="HTML", reply_markup=kb,
                                   disable_web_page_preview=True)
        except Exception:
            await say(self.msg, title, *lines, kb=kb)


async def chat_action(ctx, msg, action):
    try:
        await ctx.bot.send_chat_action(msg.chat_id, action)
    except Exception:
        pass


# ================= ডেটা: ইউজার ও প্রিমিয়াম =================
def now():
    return datetime.now(timezone.utc)


def today():
    return now().strftime("%Y-%m-%d")


def fmt(dt):
    return dt.strftime("%d %b %Y") + " (UTC)"


def load_users():
    try:
        d = json.loads(USERS_FILE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    d.setdefault("users", [])
    d.setdefault("premium", {})
    d.setdefault("paused", {})
    d.setdefault("plan", {})
    return d


def save_users(d):
    USERS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def premium_until(uid):
    s = load_users()["premium"].get(str(uid))
    try:
        return datetime.fromisoformat(s) if s else None
    except Exception:
        return None


def is_premium(uid):
    u = premium_until(uid)
    return bool(u and u > now())


def is_full(uid):
    """অ্যাডমিন, যোগ করা ইউজার বা প্রিমিয়াম = সীমাহীন।"""
    return uid == ADMIN_ID or uid in load_users()["users"] or is_premium(uid)


def invoice_state(inv):
    try:
        return json.loads(INVOICES_FILE.read_text(encoding="utf-8")).get("done", {}).get(inv)
    except Exception:
        return None


def mark_invoice(inv, state):
    try:
        d = json.loads(INVOICES_FILE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    done = d.setdefault("done", {})
    done[inv] = state
    if len(done) > 500:                      # পুরোনো রেকর্ড ছেঁটে ফেলা
        for k in list(done)[:100]:
            done.pop(k, None)
    INVOICES_FILE.write_text(json.dumps(d), encoding="utf-8")


def grant_premium(uid, days):
    d = load_users()
    cur = premium_until(uid)
    base = max(now(), cur) if cur else now()
    new = base + timedelta(days=days)
    d["premium"][str(uid)] = new.isoformat(timespec="seconds")
    prev = int(d["plan"].get(str(uid), 0)) if (cur and cur > now()) or str(uid) in d["paused"] else 0
    d["plan"][str(uid)] = max(prev, int(days))          # কোন প্ল্যান কেনা (Bulk-এর জন্য ≥৩০)
    save_users(d)
    return new


def suspend_premium(uid):
    """প্রিমিয়াম সাময়িক বন্ধ করে, বাকি সময় জমিয়ে রাখে। বাকি সেকেন্ড ফেরত দেয় (চালু না থাকলে None)।"""
    d = load_users()
    exp = premium_until(uid)
    if not exp or exp <= now():
        return None
    secs = int((exp - now()).total_seconds())
    d["premium"].pop(str(uid), None)
    d["paused"][str(uid)] = secs
    save_users(d)
    return secs


def restore_premium(uid):
    """বন্ধ করা প্রিমিয়াম ফিরিয়ে দেয়, জমানো বাকি সময় এখান থেকে শুরু হয়। (নতুন মেয়াদ, বাকি সেকেন্ড) ফেরত দেয়।"""
    d = load_users()
    secs = d["paused"].pop(str(uid), None)
    if secs is None:
        return None
    cur = premium_until(uid)
    base = max(now(), cur) if cur else now()
    new = base + timedelta(seconds=secs)
    d["premium"][str(uid)] = new.isoformat(timespec="seconds")
    save_users(d)
    return new, secs


def days_txt(secs):
    return f"{max(1, -(-int(secs) // 86400))} দিন"


# ---- সদস্য তালিকা (যারা বট চালু করেছে) ও ব্লক ----
def load_members():
    try:
        return json.loads(MEMBERS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_members(d):
    MEMBERS_FILE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


_LAST_SEEN = {}


def touch_member(user):
    """সদস্য তালিকায় যোগ/আপডেট করে। নতুন হলে True।"""
    d = load_members()
    k = str(user.id)
    new = k not in d
    ts = time.time()
    if new or ts - _LAST_SEEN.get(k, 0) > 3600:
        rec = d.get(k) or {"first": now().isoformat(timespec="seconds")}
        rec["name"] = user.full_name
        rec["username"] = user.username or ""
        rec["last"] = now().isoformat(timespec="seconds")
        d[k] = rec
        _LAST_SEEN[k] = ts
        save_members(d)
    return new


def kb_current(uid):
    return (load_members().get(str(uid)) or {}).get("kbv") == KB_VERSION


def mark_kb(uid):
    d = load_members()
    if str(uid) in d:
        d[str(uid)]["kbv"] = KB_VERSION
        save_members(d)


def is_blocked(uid):
    return bool((load_members().get(str(uid)) or {}).get("blocked"))


def set_blocked(uid, flag):
    d = load_members()
    rec = d.get(str(uid)) or {"first": now().isoformat(timespec="seconds"), "name": "—", "username": ""}
    rec["blocked"] = bool(flag)
    d[str(uid)] = rec
    save_members(d)


def wipe_user(uid):
    """ইউজারের সব ডেটা মুছে ফেলে।"""
    k = str(uid)
    m = load_members(); m.pop(k, None); save_members(m)
    u = _usage(); u.pop(k, None); USAGE_FILE.write_text(json.dumps(u), encoding="utf-8")
    ln = _all_links(); ln.pop(k, None); LINKS_FILE.write_text(json.dumps(ln, ensure_ascii=False, indent=1), encoding="utf-8")
    d = load_users()
    d["users"] = [x for x in d["users"] if x != uid]
    d["premium"].pop(k, None)
    d["paused"].pop(k, None)
    d["plan"].pop(k, None)
    save_users(d)
    t = _titles_all(); t.pop(k, None); TITLES_FILE.write_text(json.dumps(t, ensure_ascii=False), encoding="utf-8")


def hide_premium(uid):
    """অ্যাডমিন ও অ্যাড করা ইউজার প্রিমিয়ামের কিছুই দেখবে না।"""
    return uid == ADMIN_ID or uid in load_users()["users"]


def full_line(uid):
    if uid == ADMIN_ID:
        return "👑 অ্যাডমিন — সীমাহীন"
    if uid in load_users()["users"]:
        return "✅ অনুমোদিত ইউজার — সীমাহীন"
    return f"💎 প্রিমিয়াম — {fmt(premium_until(uid))} পর্যন্ত"


# ================= ডেটা: ব্যবহার ও ট্রায়াল =================
def _usage():
    try:
        return json.loads(USAGE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def used_today(uid):
    d = _usage().get(str(uid))
    return d["count"] if d and d.get("date") == today() and "count" in d else 0


def add_usage(uid, delta):
    d = _usage()
    rec = d.get(str(uid)) or {}
    rec["count"] = max(0, used_today(uid) + delta)
    rec["date"] = today()
    d[str(uid)] = rec
    USAGE_FILE.write_text(json.dumps(d), encoding="utf-8")


def trial_start(uid):
    s = (_usage().get(str(uid)) or {}).get("first")
    try:
        return datetime.fromisoformat(s) if s else None
    except Exception:
        return None


def ensure_trial(uid):
    """ট্রায়াল শুরু করে (শুধু বাটন চাপলে, একবারই)। নতুন হলে True।"""
    if is_full(uid):
        return False
    d = _usage()
    rec = d.get(str(uid)) or {}
    if rec.get("first"):
        return False
    rec["first"] = now().isoformat(timespec="seconds")
    d[str(uid)] = rec
    USAGE_FILE.write_text(json.dumps(d), encoding="utf-8")
    return True


def trial_used(uid):
    return trial_start(uid) is not None


def trial_end(uid):
    s = trial_start(uid)
    return s + timedelta(days=FREE_DAYS) if s else None


def trial_running(uid):
    e = trial_end(uid)
    return bool(e and now() < e)


def days_left(uid):
    e = trial_end(uid)
    return 0 if not e else max(0, int((e - now()).total_seconds() // 86400) + 1)


def remaining(uid):
    """সীমাহীন হলে None, নইলে আজ বাকি কয়টা।"""
    if is_full(uid):
        return None
    limit = FREE_DAILY if trial_running(uid) else PUBLIC_DAILY
    return max(0, limit - used_today(uid))


def plan_line(uid):
    r = remaining(uid)
    if r is None:
        return "সীমাহীন ✅"
    if trial_running(uid):
        return f"🎁 ট্রায়াল: {days_left(uid)} দিন বাকি, আজ বাকি {r}টা (দিনে {FREE_DAILY}টা)"
    base = f"🆓 ফ্রি: আজ বাকি {r}টা (দিনে {PUBLIC_DAILY}টা)"
    return base + (" — ট্রায়াল শেষ" if trial_used(uid) else "")


async def save_trial(uid):
    if ensure_trial(uid):
        try:
            await asyncio.to_thread(git_push, f"trial {uid}")
        except Exception:
            pass


# ================= ডেটা: সেভ করা লিংক (প্রতি ইউজারের আলাদা) =================
def _all_links():
    try:
        d = json.loads(LINKS_FILE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    if isinstance(d, list):          # পুরোনো ফরম্যাট -> অ্যাডমিনের লিংক
        d = {str(ADMIN_ID): d}
    return d


def load_links(uid):
    return _all_links().get(str(uid), [])


def save_links(uid, links):
    d = _all_links()
    d[str(uid)] = links
    LINKS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


# ================= সাহায্যকারী ফাংশন =================
_GIT_LOCK = threading.Lock()


def git_push(msg):
    def run(*a, check=True):
        return subprocess.run(a, check=check, capture_output=True, text=True)
    with _GIT_LOCK:                       # একসাথে দুটো push যাতে না চলে
        run("git", "add", "docs", "data")
        if run("git", "diff", "--cached", "--quiet", check=False).returncode == 0:
            return  # নতুন কিছু নেই
        run("git", "-c", "user.name=bot", "-c", "user.email=bot@users.noreply.github.com",
            "commit", "-m", msg)
        for _ in range(4):
            try:
                run("git", "pull", "--rebase", "--autostash")
                run("git", "push")
                return
            except subprocess.CalledProcessError:
                time.sleep(3)
        raise RuntimeError("git push failed")


def shorten(url):
    """is.gd / tinyurl / v.gd দিয়ে শর্ট করে। সব ব্যর্থ হলে আসল লিংক ফেরত দেয়।"""
    apis = [
        "https://is.gd/create.php?format=simple&url=",
        "https://tinyurl.com/api-create.php?url=",
        "https://v.gd/create.php?format=simple&url=",
    ]
    for api in apis:
        try:
            req = urllib.request.Request(
                api + urllib.parse.quote(url, safe=""), headers={"User-Agent": "Mozilla/5.0"})
            out = urllib.request.urlopen(req, timeout=10).read().decode().strip()
            if out.startswith("http"):
                return out
        except Exception:
            continue
    return url


def make_own_short(link):
    """নিজের GitHub Pages-এ ছোট রিডাইরেক্ট পেজ বানায়।"""
    while True:
        c = secrets.token_urlsafe(3).replace("-", "a").replace("_", "b")
        path = DOCS / "go" / f"{c}.html"
        if not path.exists():
            break
    path.write_text(GO_PAGE.format(
        dest=html.escape(link, quote=True),
        dest_js=json.dumps(link).replace("<", "\\u003c")), encoding="utf-8")
    return f"{BASE}/go/{c}.html"


def wait_live(url, tries=36):
    for _ in range(tries):
        try:
            if urllib.request.urlopen(url, timeout=10).status == 200:
                return True
        except Exception:
            pass
        time.sleep(5)
    return False


# ================= প্ল্যান ও বাটন =================
def bdt(days):
    return int(PLANS[days][1] * DOLLAR_RATE + 0.5)


def plans_lines():
    out = []
    for days, (n, usd, _) in PLANS.items():
        out.append(f"{ICON[days]} {h(n)} — ${usd} (৳{bdt(days)})")
    out.append("")
    out.append(f"📩 পেমেন্টের পর যোগাযোগ: {h(ADMIN_USERNAME)}")
    return out


def plans_keyboard():
    return IKM([[IKB(f"{ICON[d]} {PLAN_EN[d]} — ${usd} (৳{bdt(d)})", callback_data=f"plan:{d}")]
                for d, (_, usd, _) in PLANS.items()])


def plans_menu(uid):
    """ট্রায়াল (নেওয়া না হলে) + ১৫ দিন + ১ মাসের বাটন।"""
    rows = []
    if not is_full(uid) and not trial_used(uid):
        rows.append([IKB(f"🎁 Start {FREE_DAYS}-Day Trial", callback_data="free")])
    rows += [list(r) for r in plans_keyboard().inline_keyboard]
    return IKM(rows)


def overview_lines(uid):
    p15, p30 = PLANS[15], PLANS[30]
    return [
        "🆓 <b>ফ্রি</b> (সবার জন্য, নিতে হয় না)",
        f"   • দিনে {PUBLIC_DAILY}টা লিংক",
        "",
        f"🎁 <b>{FREE_DAYS} দিনের ট্রায়াল</b> (একবার, বাটন চাপলে)",
        f"   • দিনে {FREE_DAILY}টা লিংক, {FREE_LINKS}টা সেভ",
        "",
        f"💎 <b>{h(p15[0])}</b> — ${p15[1]} (৳{bdt(15)})",
        "   • সীমাহীন লিংক ও সেভ, নিজের শিরোনাম",
        "",
        f"👑 <b>{h(p30[0])}</b> — ${p30[1]} (৳{bdt(30)})",
        "   • ১৫ দিনের সব সুবিধা, মেয়াদ ৩০ দিন",
        f"   • 📦 Bulk Links: একবারে {BULK_MAX}টা ছবির {BULK_MAX}টা লিংক",
        "",
        f"📌 আপনার অবস্থা: {h(plan_line(uid))}",
        f"📩 যোগাযোগ: {h(ADMIN_USERNAME)}",
    ]


# ---- নিচের কীবোর্ড (শুধু দরকারি বাটন) ----
B_NEW = "✨ New Link"
B_NEW_L = B_NEW + " 💎"
B_PLAN = "📊 My Plan"
B_PREM = "👑 Premium"
B_MORE = "☰ More"
B_SUP = "💬 Support"
ACTION_BY_LABEL = {B_NEW: "new", B_NEW_L: "new", B_PLAN: "plan", B_PREM: "prem", B_MORE: "more", B_SUP: "sup"}
# আগের সংস্করণের পুরোনো বাটন (স্ক্রিনে থেকে গেলে যাতে কাজ করে)
_LEGACY = {
    "new": ["🖼️ নতুন লিংক বানান", "✨ নতুন লিংক বানান"],
    "save": ["➕ লিংক সেভ করুন", "📌 লিংক সেভ করুন"],
    "links": ["🔗 আমার লিংক"],
    "title": ["✏️ নিজের শিরোনাম"],
    "plan": ["📊 আমার প্ল্যান"],
    "prem": ["💎 প্রিমিয়াম নিন", "👑 প্রিমিয়াম প্ল্যান"],
    "id": ["🆔 আমার ID"],
    "sup": ["📩 সাপোর্ট", "💬 সাপোর্ট"],
}
LEGACY = {}
for _act, _labels in _LEGACY.items():
    for _lb in _labels:
        for _v in {_lb, _lb.replace("\ufe0f", "")}:
            LEGACY[_v] = _act
            LEGACY[_v + " 💎"] = _act
ALL_LABELS = list(ACTION_BY_LABEL) + list(LEGACY)
MENU_FILTER = filters.Regex("^(?:" + "|".join(re.escape(b) for b in ALL_LABELS) + ")$")


def main_kb(uid):
    r = remaining(uid)
    new = B_NEW if (r is None or r > 0) else B_NEW_L
    return ReplyKeyboardMarkup([[KB(new, "primary")], [KB(B_PLAN, "success"), KB(B_SUP, "success") if hide_premium(uid) else KB(B_PREM, "primary")],
                                [KB(B_MORE, "primary")]],
                               resize_keyboard=True,
                               is_persistent=True, input_field_placeholder="Send a photo or tap a button")


def more_keyboard(uid):
    full = is_full(uid)
    save_locked = (not full) and (not trial_running(uid) or len(load_links(uid)) >= FREE_LINKS)
    rows = [
        [IKB("📌 Save Link" + (" 💎" if save_locked else ""), callback_data="m:save"),
         IKB("🔗 My Links", callback_data="m:links")],
        [IKB("✏️ Custom Title" + ("" if full else " 💎"), callback_data="m:title")],
        [IKB("🆔 My ID", callback_data="m:id"), IKB("💬 Support", callback_data="m:sup")],
    ]
    if bulk_allowed(uid):                      # শুধু ৩০ দিনের প্ল্যান, অ্যাডমিন ও অ্যাডেড ইউজার দেখে
        rows.insert(0, [IKB("📦 Bulk Links", callback_data="m:bulk"), IKB("🗂 Title Bank", callback_data="m:titles")])
    return IKM(rows)


def admin_only(fn):
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if update.effective_user.id != ADMIN_ID:
            await say(update.effective_message, "⛔ অনুমতি নেই", "এটা শুধু অ্যাডমিনের জন্য।")
            return
        return await fn(update, ctx)
    return wrapper


async def gate(update: Update):
    """আজকের সীমা শেষ হলে প্ল্যান দেখায়।"""
    uid = update.effective_user.id
    r = remaining(uid)
    if r is None or r > 0:
        return True
    if trial_running(uid):
        lines = [f"আজকের ট্রায়াল সীমা ({FREE_DAILY}টা) শেষ।", "কাল আবার পাবেন, অথবা প্রিমিয়াম নিন।"]
    elif trial_used(uid):
        lines = [f"আজকের ফ্রি লিংক ({PUBLIC_DAILY}টা) শেষ,", f"আর আপনার {FREE_DAYS} দিনের ট্রায়াল শেষ।",
                 "আরও ব্যবহার করতে প্রিমিয়াম নিন।"]
    else:
        lines = [f"আজকের ফ্রি লিংক ({PUBLIC_DAILY}টা) শেষ।", "আরও ব্যবহার করতে প্ল্যান বেছে নিন 👇"]
    await say(update.effective_message, "⏳ সীমা শেষ", *lines, "", *plans_lines(), kb=plans_menu(uid))
    return False


# ================= /start, /status, /premium, /myid =================
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msg = update.effective_message
    if is_full(uid):
        await say(msg, "👋 স্বাগতম", f"আপনার প্ল্যান: {h(full_line(uid))}", "",
                  "ছবি পাঠান 🖼️ বা নিচের বাটন চাপুন 👇")
    else:
        await say(msg, "👋 স্বাগতম! প্ল্যান দেখুন", *overview_lines(uid), kb=plans_menu(uid))
    await msg.reply_text("⌨️ মেনু চালু হয়েছে — ছবি পাঠিয়ে শুরু করুন 🖼️", reply_markup=main_kb(uid))
    return WAIT_PHOTO


async def status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msg = update.effective_message
    if is_full(uid):
        await say(msg, "📊 আমার প্ল্যান", h(full_line(uid)))
    else:
        await say(msg, "📊 আমার প্ল্যান", h(plan_line(uid)), "", "আরও সুবিধা চাইলে 👇", "", *plans_lines(),
                  kb=plans_menu(uid))


async def premium(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if hide_premium(uid):
        await say(update.effective_message, "✅ সীমাহীন অ্যাক্সেস", "আপনার সীমাহীন অ্যাক্সেস আছে।",
                  "প্রিমিয়াম নেওয়ার দরকার নেই।")
        return
    await say(update.effective_message, "👑 প্রিমিয়াম প্ল্যান", *plans_lines(), "", "প্ল্যান বেছে নিন 👇",
              kb=plans_menu(uid), effect=EFFECT_HEART)


async def myid(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await say(update.effective_message, "🆔 আমার ID", code(update.effective_user.id), "(ট্যাপ করলে কপি হবে)")


async def free_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    msg = q.message
    if is_full(uid):
        await say(msg, "✅ আপনার প্ল্যান", f"আপনার প্ল্যান আগে থেকেই সীমাহীন।", h(full_line(uid)))
        return
    if trial_running(uid):
        await say(msg, "🎁 ট্রায়াল চলছে", h(plan_line(uid)))
        return
    if trial_used(uid):
        await say(msg, "⏳ ট্রায়াল নেওয়া হয়ে গেছে", f"আপনি আগেই {FREE_DAYS} দিনের ট্রায়াল নিয়েছেন।",
                  "চালিয়ে যেতে প্রিমিয়াম নিন।", "", *plans_lines(), kb=plans_keyboard())
        return
    await save_trial(uid)
    await msg.reply_text("⌨️ মেনু আপডেট", reply_markup=main_kb(uid))
    await say(msg, f"🎁 {FREE_DAYS} দিনের ট্রায়াল চালু!", h(plan_line(uid)), "", "এখন ছবি পাঠিয়ে শুরু করুন 🖼️")


# ================= মেনু অ্যাকশন (কীবোর্ড বাটন ও ☰ More) =================
async def run_action(action, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msg = update.effective_message
    if action == "new":
        if not await gate(update):
            return ConversationHandler.END
        ctx.user_data.pop("pid", None)
        ctx.user_data.pop("title", None)
        ctx.user_data.pop("bulk", None)
        ctx.user_data.pop("card", None)
        _cancel_bulk_job(ctx, uid)
        note = ("ক্যাপশনে শিরোনাম লিখলে কার্ডে দেখাবে" if is_full(uid)
                else "💎 নিজের শিরোনাম শুধু প্রিমিয়ামে")
        await say(msg, "✨ নতুন লিংক", "ছবি পাঠান 🖼️", "", note, effect=EFFECT_FIRE)
        return WAIT_PHOTO
    if action == "save":
        return await add_start(update, ctx)
    if action == "bulk":
        return await bulk_start(update, ctx)
    if action == "titles":
        if bulk_allowed(uid):
            await say(msg, *bank_view(uid)[:1], *bank_view(uid)[1], kb=bank_view(uid)[2])
        return None
    if action == "links":
        await links_cmd(update, ctx)
    elif action == "title":
        if is_full(uid):
            await say(msg, "✏️ নিজের শিরোনাম", "ছবি পাঠানোর পর বট শিরোনাম জানতে চাইবে।",
                      "চাইলে Skip চাপতে পারবেন।")
        else:
            await say(msg, "💎 প্রিমিয়াম ফিচার", "নিজের শিরোনাম শুধু প্রিমিয়ামে।",
                      "ফ্রিতে কার্ডে \"Watch Now\" বসে।", "", *plans_lines(), kb=plans_menu(uid))
    elif action == "plan":
        await status(update, ctx)
    elif action == "prem":
        await premium(update, ctx)
    elif action == "id":
        await myid(update, ctx)
    elif action == "sup":
        await say(msg, "💬 সাপোর্ট", f"যোগাযোগ: {h(ADMIN_USERNAME)}")
    elif action == "more":
        await say(msg, "☰ আরও অপশন", "নিচ থেকে বেছে নিন 👇", kb=more_keyboard(uid))
    return None


async def menu_router(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text
    if t in LEGACY and t not in ACTION_BY_LABEL:       # পুরোনো কীবোর্ড -> নতুন কীবোর্ড পাঠানো
        action = LEGACY[t]
        await update.message.reply_text("⌨️ মেনু আপডেট হয়েছে", reply_markup=main_kb(update.effective_user.id))
    else:
        action = ACTION_BY_LABEL[t]
    return await run_action(action, update, ctx)


TOASTS = {"new": "✨ নতুন লিংক...", "save": "📌 স্মার্ট লিংক সেভ...", "links": "🔗 লিংকগুলো আনছি...",
          "title": "✏️ শিরোনাম...", "plan": "📊 প্ল্যান দেখাচ্ছি...", "prem": "👑 প্রিমিয়াম...",
          "id": "🆔 আপনার ID...", "sup": "💬 সাপোর্ট...", "more": "☰ আরও অপশন...",
          "bulk": "📦 Bulk চালু হচ্ছে...", "titles": "🗂 Title Bank খুলছি..."}


async def cb_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    act = q.data.split(":", 1)[1]
    await q.answer(TOASTS.get(act))
    return await run_action(act, update, ctx)


# ================= ধাপ ১: ছবি -> ছবির লিংক =================
async def got_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    info = ctx.user_data.pop("await_proof", None)
    if info:                                   # পেমেন্টের স্ক্রিনশট
        await send_proof(update, ctx, info)
        return ConversationHandler.END
    if not await gate(update):
        return ConversationHandler.END

    uid = update.effective_user.id
    ctx.user_data["uid"] = uid
    if m.photo:
        file_id = m.photo[-1].file_id
    elif m.document and (m.document.mime_type or "").startswith("image/"):
        file_id = m.document.file_id
    else:
        await say(m, "⚠️ ছবি নয়", "এটা ছবি নয়, ছবি পাঠান 🖼️")
        return WAIT_PHOTO

    await chat_action(ctx, m, "upload_photo")
    prog = Progress(m, "⏳ ছবি প্রসেস হচ্ছে", frames=SMASH_FRAMES)
    await prog.start(1, "ছবি নামানো হচ্ছে...")
    pid = secrets.token_urlsafe(6).replace("-", "a").replace("_", "b")
    try:
        f = await ctx.bot.get_file(file_id)
        img_path = DOCS / "img" / f"{pid}.jpg"
        await f.download_to_drive(img_path)
        (DOCS / "img" / f"{pid}_raw.jpg").write_bytes(img_path.read_bytes())
        await prog.update(3, "☁️ ছবির লিংক বানানো হচ্ছে...")
        await asyncio.to_thread(git_push, f"image {pid}")
    except Exception as e:
        await prog.finish("⚠️ ছবি সেভ হয়নি", h(str(e)[:200]), "আবার ছবি পাঠান।", fast=True)
        return WAIT_PHOTO

    ctx.user_data["pid"] = pid
    cap = (m.caption or "").strip()
    ctx.user_data["card"] = new_card(cap[:150] if (cap and is_full(uid)) else None)
    await prog.finish("🖼️ ছবির লিংক রেডি", code(f"{BASE}/img/{pid}.jpg"), "(ট্যাপ করলে কপি হবে)")

    if is_full(uid):                             # প্রিমিয়াম: কার্ড এডিটর (সব বাটনে)
        await show_card_editor(m, ctx, uid)
        return WAIT_TITLE
    if cap:
        await say(m, "💎 শিরোনাম লক", "নিজের শিরোনাম শুধু প্রিমিয়ামে।", "ফ্রিতে কার্ডে \"Watch Now\" বসবে।")
    await ask_link(m, uid)
    return WAIT_LINK


# ================= ধাপ ২: শিরোনাম ও ভিডিও ওভারলে (প্রিমিয়াম CARD EDITOR) =================
CARD_FIELDS = {
    "title": ("✏️ Headline", "কার্ডের হেডলাইন লিখে পাঠান", 150),
    "desc": ("📝 Description", "হেডলাইনের নিচের বর্ণনাটা লিখে পাঠান", 300),
    "dur": ("⏱ Video Duration", "ভিডিওর সময়/ডিউরেশন লিখে পাঠান (যেমন: 04:18 বা 12:35)", 12),
}

PLAY_STYLES = [
    ("dark", "⚫ Dark"),
    ("orange", "🟠 Orange"),
    ("red", "🔴 Red"),
    ("light", "⚪ Light"),
]
PLAY_SIZES = ["S", "M", "L"]
BADGES = ["Off", "4K HD", "LIVE", "NEW"]


def new_card(title=None):
    return {
        "title": title,
        "desc": None,
        "play": True,
        "play_style": "dark",
        "play_size": "M",
        "badge": "LIVE",
        "scrubber": True,
        "dur": "04:18",
        "dur_corner": "right",
        "await": None,
        "msg": None,
    }


def _load_font(size):
    from PIL import ImageFont
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "arialbd.ttf",
    ):
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def render_card_overlays(src_path, dst_path, c):
    """ছবির ওপর Play Button, Top-Left Broadcast Badge, Player Scrubber Bar ও Video Duration আঁকে।"""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return False
    try:
        im = Image.open(src_path).convert("RGBA")
        W, H = im.size
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        # 1. Top-Left Broadcast Badge (Off / 4K HD / LIVE / NEW)
        badge = c.get("badge") or "Off"
        if badge != "Off":
            b_size = max(16, min(W, H) // 24)
            font = _load_font(b_size)
            label = f"● {badge}" if badge == "LIVE" else badge
            l, t, r, b = d.textbbox((0, 0), label, font=font)
            tw, th = r - l, b - t
            pad_x, pad_y = max(10, b_size // 2), max(6, b_size // 3)
            bx, by = max(14, W // 35), max(14, H // 35)
            bg_col = (220, 38, 38, 235) if badge == "LIVE" else (
                (234, 88, 12, 235) if badge == "NEW" else (17, 24, 39, 225)
            )
            d.rounded_rectangle(
                (bx, by, bx + tw + 2 * pad_x, by + th + 2 * pad_y),
                radius=max(6, b_size // 3),
                fill=bg_col,
            )
            d.text((bx + pad_x - l, by + pad_y - t), label, font=font, fill=(255, 255, 255, 255))

        # 2. Center Play Button (Dark / Orange / Red / Light + Size S / M / L)
        if c.get("play", True):
            sz_map = {"S": 0.13, "M": 0.17, "L": 0.22}
            mult = sz_map.get(c.get("play_size", "M"), 0.17)
            rad = max(24, int(min(W, H) * mult * 0.5))
            cx, cy = W // 2, H // 2
            st = c.get("play_style", "dark")
            if st == "orange":
                fill_c, ring_c, tri_c = (234, 88, 12, 235), (255, 255, 255, 230), (255, 255, 255, 255)
            elif st == "red":
                fill_c, ring_c, tri_c = (220, 38, 38, 235), (255, 255, 255, 230), (255, 255, 255, 255)
            elif st == "light":
                fill_c, ring_c, tri_c = (255, 255, 255, 235), (17, 24, 39, 180), (17, 24, 39, 255)
            else:  # dark
                fill_c, ring_c, tri_c = (15, 23, 42, 215), (255, 255, 255, 235), (255, 255, 255, 255)

            d.ellipse((cx - rad - 3, cy - rad - 1, cx + rad + 3, cy + rad + 5), fill=(0, 0, 0, 90))
            d.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=fill_c, outline=ring_c, width=max(2, rad // 14))
            t_r = int(rad * 0.44)
            ox = int(rad * 0.08)
            pts = [
                (cx - int(t_r * 0.7) + ox, cy - t_r),
                (cx - int(t_r * 0.7) + ox, cy + t_r),
                (cx + t_r + ox, cy),
            ]
            d.polygon(pts, fill=tri_c)

        # 3. Bottom Scrubber Bar (Red/coral timeline bar)
        scrubber_on = c.get("scrubber", True)
        bar_h = max(5, H // 95)
        if scrubber_on:
            grad_h = max(36, H // 7)
            for gy in range(grad_h):
                alpha = int(145 * (gy / grad_h))
                d.line([(0, H - grad_h + gy), (W, H - grad_h + gy)], fill=(0, 0, 0, alpha))
            y0 = H - bar_h
            d.rectangle((0, y0, W, H), fill=(255, 255, 255, 95))
            prog_w = int(W * 0.36)
            d.rectangle((0, y0, prog_w, H), fill=(239, 68, 68, 250))
            knob_r = max(6, bar_h + 2)
            d.ellipse((prog_w - knob_r, y0 + bar_h // 2 - knob_r, prog_w + knob_r, y0 + bar_h // 2 + knob_r),
                      fill=(239, 68, 68, 255), outline=(255, 255, 255, 255), width=2)

        # 4. Timestamp / Video Duration Badge (Bottom Left or Right)
        dur = (c.get("dur") or "").strip()
        if dur:
            d_size = max(15, min(W, H) // 26)
            font = _load_font(d_size)
            l, t, r, b = d.textbbox((0, 0), dur, font=font)
            tw, th = r - l, b - t
            pad_x, pad_y = max(8, d_size // 2), max(4, d_size // 4)
            margin_x = max(14, W // 35)
            margin_y = (bar_h + max(10, H // 45)) if scrubber_on else max(14, H // 35)
            box_w, box_h = tw + 2 * pad_x, th + 2 * pad_y
            dx = margin_x if c.get("dur_corner", "right") == "left" else (W - box_w - margin_x)
            dy = H - box_h - margin_y
            d.rounded_rectangle((dx, dy, dx + box_w, dy + box_h), radius=max(5, d_size // 4), fill=(0, 0, 0, 210))
            d.text((dx + pad_x - l, dy + pad_y - t), dur, font=font, fill=(255, 255, 255, 255))

        out = Image.alpha_composite(im, ov).convert("RGB")
        out.save(dst_path, "JPEG", quality=90)
        return True
    except Exception:
        return False


def card_kb(uid, c):
    st_label = dict(PLAY_STYLES).get(c["play_style"], "⚫ Dark")
    rows = [
        [IKB("✏️ Headline", callback_data="cd:title"), IKB("📝 Description", callback_data="cd:desc")],
        [IKB(f"▶️ Play: {'ON' if c['play'] else 'OFF'}", callback_data="cd:play"),
         IKB(f"🎨 {st_label}", callback_data="cd:pstyle"),
         IKB(f"📐 Size: {c['play_size']}", callback_data="cd:psize")],
        [IKB(f"🏷 Badge: {c['badge']}", callback_data="cd:badge"),
         IKB(f"📊 Scrubber: {'ON' if c['scrubber'] else 'OFF'}", callback_data="cd:scrub")],
        [IKB(f"⏱ Duration: {c['dur'] or 'Off'}", callback_data="cd:dur"),
         IKB(f"📍 Corner: {c['dur_corner'].title()}", callback_data="cd:corner")],
        [IKB("👁 Live Share Preview", callback_data="cd:preview")],
    ]
    if load_titles(uid):
        rows.append([IKB("🔀 Random Headline", callback_data="cd:rand"), IKB("🗂 Choose", callback_data="ti:choose")])
    elif bulk_allowed(uid):
        rows.append([IKB("🗂 Title Bank", callback_data="m:titles")])
    rows.append([IKB("↺ Reset", callback_data="cd:reset"), IKB("▶ Continue", callback_data="cd:go")])
    return IKM(rows)


def card_view(uid, c):
    t = c["title"] or ""
    head = h(t.splitlines()[0][:150]) if t else "Watch Now <i>(ডিফল্ট)</i>"
    st_label = dict(PLAY_STYLES).get(c["play_style"], "⚫ Dark")
    play_txt = f"ON ✅ ({st_label} · {c['play_size']})" if c["play"] else "OFF"
    lines = [
        f"✏️ <b>Headline:</b> {head}  <i>({len(t)}/150)</i>",
        f"📝 <b>Description:</b> {h(c['desc'][:90]) if c['desc'] else '—'}  <i>({len(c['desc'] or '')}/300)</i>",
        f"▶️ <b>Play Button:</b> {play_txt}",
        f"🏷 <b>Broadcast Badge:</b> {h(c['badge'])}   📊 <b>Scrubber:</b> {'ON ✅' if c['scrubber'] else 'OFF'}",
        f"⏱ <b>Duration:</b> {h(c['dur']) if c['dur'] else 'OFF'}   📍 <b>Corner:</b> {c['dur_corner'].title()}",
        "",
        "বাটন চেপে সেট করুন, প্রিভিউ দেখতে 👁 চাপুন, শেষে ▶ Continue চাপুন 👇",
    ]
    return "🎨 CARD EDITOR", lines, card_kb(uid, c)


async def show_card_editor(msg, ctx, uid):
    c = ctx.user_data["card"]
    if c.get("msg"):
        await _clear_kb(c["msg"])
    title, lines, kb = card_view(uid, c)
    c["msg"] = await say(msg, title, *lines, kb=kb)


async def _redraw(q, ctx, uid):
    await render(q, *card_view(uid, ctx.user_data["card"]))


async def card_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    c = ctx.user_data.get("card")
    if not c:
        await q.answer("⌛ বাটনটা পুরোনো। নতুন করে ছবি পাঠান।", show_alert=True)
        return WAIT_PHOTO
    act = q.data.split(":")[1]
    if act in CARD_FIELDS:
        label, ask, n = CARD_FIELDS[act]
        c["await"] = act
        await q.answer("✍️ লিখে পাঠান")
        extra = ["যেমন: 04:18 বা 1:05:20 (বন্ধ করতে - লিখুন)"] if act == "dur" else []
        await say(q.message, label, f"<b>{ask}</b>", f"(সর্বোচ্চ {n} অক্ষর)", *extra, "মুছতে শুধু - (ড্যাশ) লিখুন।",
                  kb=IKM([[IKB("⬅ Back", callback_data="cd:back")]]))
        return WAIT_TITLE
    if act == "back":
        c["await"] = None
        await q.answer()
        await _clear_kb(q.message)
        await show_card_editor(q.message, ctx, uid)
        return WAIT_TITLE
    if act == "go":
        await q.answer()
        c["await"] = None
        await _clear_kb(q.message)
        await ask_link(q.message, uid)
        return WAIT_LINK
    if act == "play":
        c["play"] = not c["play"]
        await q.answer("▶️ Play Button " + ("ON" if c["play"] else "OFF"))
    elif act == "pstyle":
        keys = [k for k, _ in PLAY_STYLES]
        idx = (keys.index(c["play_style"]) + 1) % len(keys) if c["play_style"] in keys else 0
        c["play_style"] = keys[idx]
        await q.answer("🎨 " + dict(PLAY_STYLES)[c["play_style"]])
    elif act == "psize":
        idx = (PLAY_SIZES.index(c["play_size"]) + 1) % len(PLAY_SIZES) if c["play_size"] in PLAY_SIZES else 1
        c["play_size"] = PLAY_SIZES[idx]
        await q.answer("📐 Size: " + c["play_size"])
    elif act == "badge":
        idx = (BADGES.index(c["badge"]) + 1) % len(BADGES) if c["badge"] in BADGES else 0
        c["badge"] = BADGES[idx]
        await q.answer("🏷 Badge: " + c["badge"])
    elif act == "scrub":
        c["scrubber"] = not c["scrubber"]
        await q.answer("📊 Scrubber Bar " + ("ON" if c["scrubber"] else "OFF"))
    elif act == "corner":
        c["dur_corner"] = "left" if c["dur_corner"] == "right" else "right"
        await q.answer("📍 Badge Corner: " + c["dur_corner"].title())
    elif act == "preview":
        pid = ctx.user_data.get("pid")
        raw_p = DOCS / "img" / f"{pid}_raw.jpg"
        main_p = DOCS / "img" / f"{pid}.jpg"
        if not raw_p.exists() and main_p.exists():
            raw_p.write_bytes(main_p.read_bytes())
        if not raw_p.exists():
            await q.answer("⚠️ ছবি পাওয়া যায়নি", show_alert=True)
            return WAIT_TITLE
        await q.answer("👁 প্রিভিউ তৈরি হচ্ছে...")
        prev_p = DOCS / "img" / f"{pid}_prev.jpg"
        await asyncio.to_thread(render_card_overlays, raw_p, prev_p, c)
        t_head = (c["title"] or "Watch Now").splitlines()[0][:150]
        t_desc = c["desc"] or ""
        cap = f"👁 <b>LIVE SHARE PREVIEW</b>\n\n<b>{h(t_head)}</b>" + (f"\n{h(t_desc)}" if t_desc else "")
        try:
            with open(prev_p, "rb") as fp:
                await q.message.reply_photo(fp, caption=cap[:1024], parse_mode="HTML")
        except Exception as e:
            await say(q.message, "⚠️ প্রিভিউ এরর", h(str(e)[:150]))
        finally:
            try:
                prev_p.unlink(missing_ok=True)
            except Exception:
                pass
        return WAIT_TITLE
    elif act == "reset":
        ctx.user_data["card"] = c = new_card()
        await q.answer("↺ সব রিসেট")
    elif act == "rand":
        bank = load_titles(uid)
        if not bank:
            await q.answer("🗂 Title Bank খালি", show_alert=True)
            return WAIT_TITLE
        c["title"] = secrets.choice(bank)[:150]
        await q.answer("🔀 " + c["title"][:150])
    else:
        await q.answer()
    await _redraw(q, ctx, uid)
    return WAIT_TITLE


async def card_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    uid = update.effective_user.id
    c = ctx.user_data.get("card")
    if not c:
        return WAIT_PHOTO
    t = (m.text or "").strip()
    f = c.get("await") or "title"
    c["await"] = None
    if t == "-":
        val = None
    else:
        val = t[:CARD_FIELDS[f][2]]
    c[f] = val
    await show_card_editor(m, ctx, uid)
    return WAIT_TITLE


async def title_pick_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Title Bank থেকে বেছে নেওয়া (🗂 Choose / 🔀 Shuffle)।"""
    q = update.callback_query
    uid = q.from_user.id
    c = ctx.user_data.get("card")
    p = q.data.split(":")
    act = p[1]
    if not c:
        await q.answer("⌛ বাটনটা পুরোনো।", show_alert=True)
        return WAIT_PHOTO
    bank = load_titles(uid)
    if not bank:
        await q.answer("🗂 Title Bank খালি", show_alert=True)
        return WAIT_TITLE
    if act == "p":
        i = int(p[2])
        if i >= len(bank):
            await q.answer("শিরোনামটা পাওয়া যায়নি।", show_alert=True)
            return WAIT_TITLE
        c["title"] = bank[i][:150]
        await q.answer("✅ " + c["title"][:150])
        await _redraw(q, ctx, uid)
    elif act in ("choose", "shuffle"):
        await q.answer("🎲 ...")
        idx = secrets.SystemRandom().sample(range(len(bank)), min(6, len(bank)))
        rows = [[IKB(bank[i][:45], callback_data=f"ti:p:{i}")] for i in idx]
        rows.append([IKB("🔀 Shuffle", callback_data="ti:shuffle"), IKB("⬅ Back", callback_data="ti:back")])
        await render(q, "🗂 শিরোনাম বেছে নিন",
                     ["নিচ থেকে একটায় ট্যাপ করুন 👇", f"(মোট {len(bank)}টা, 🔀 Shuffle দিলে নতুন ৬টা)"], IKM(rows))
    else:
        await q.answer()
        await _redraw(q, ctx, uid)
    return WAIT_TITLE


# ================= ধাপ ৩: লিংক নেওয়া =================
async def ask_link(msg, uid):
    links = load_links(uid)
    if links:
        kb = IKM([[IKB(f"🔗 {l['title'][:40]}", callback_data=f"pick:{i}")] for i, l in enumerate(links)])
        await say(msg, "🔗 স্মার্ট লিংক", "<b>আপনার স্মার্ট লিংকটি দিন</b>",
                  "অথবা সেভ করা থাকলে নিচ থেকে নির্বাচন করুন 👇", kb=kb)
    else:
        await say(msg, "🔗 স্মার্ট লিংক", "<b>আপনার স্মার্ট লিংকটি দিন</b>", "",
                  "(সেভ করে রাখলে পরে এখান থেকে নির্বাচন করতে পারবেন:", "☰ More → Save Link)")


async def got_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    link = (m.text or "").strip()
    if not link.startswith(("http://", "https://")):
        await say(m, "⚠️ ভুল লিংক", "লিংক https:// দিয়ে শুরু হতে হবে।", "আবার পাঠান বা বাটন চাপুন।")
        return WAIT_LINK
    return await finish(m, ctx, link)


async def pick(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("⏳ Working...")
    links = load_links(q.from_user.id)
    i = int(q.data.split(":")[1])
    if i >= len(links):
        await say(q.message, "⚠️ পাওয়া যায়নি", "লিংকটা পাওয়া যায়নি, ☰ More → My Links দেখুন।")
        return WAIT_LINK
    await say(q.message, "✅ বেছেছেন", h(links[i]["title"]))
    return await finish(q.message, ctx, links[i]["url"])


async def stale_btn(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("⌛ বাটনটা পুরোনো হয়ে গেছে। নতুন করে শুরু করুন।", show_alert=True)


# ================= ধাপ ৪: শর্ট করা, জোড়া লাগানো, ফাইনাল লিংক =================
async def finish(msg, ctx, link):
    pid = ctx.user_data.get("pid")
    if not pid:
        await say(msg, "⚠️ আগে ছবি দিন", "আগে ছবি পাঠান 🖼️")
        return WAIT_PHOTO
    uid = ctx.user_data.get("uid", 0)

    await chat_action(ctx, msg, "typing")
    prog = Progress(msg, "⚙️ ফাইনাল লিংক বানানো হচ্ছে", frames=JOIN_FRAMES)
    await prog.start(0, "শুরু হচ্ছে...")

    await prog.update(1, "✂️ লিংক শর্ট করা হচ্ছে...")
    short_shown = None
    if SHORTEN == "own":
        link = make_own_short(link)
        short_shown = link
    elif SHORTEN == "ext":
        short = await asyncio.to_thread(shorten, link)
        if short != link:
            short_shown = short
        link = short

    await prog.update(2, "🧩 ছবির সাথে জোড়া লাগানো হচ্ছে...")
    full = is_full(uid)
    card = ctx.user_data.get("card") or new_card()
    raw_p = DOCS / "img" / f"{pid}_raw.jpg"
    main_p = DOCS / "img" / f"{pid}.jpg"
    if full:
        src_p = raw_p if raw_p.exists() else main_p
        await asyncio.to_thread(render_card_overlays, src_p, main_p, card)
    try:
        raw_p.unlink(missing_ok=True)
    except Exception:
        pass
    lines = (card["title"] or "").splitlines() if full else []
    title = html.escape(lines[0][:150]) if lines else "Watch Now"
    dsc_raw = (card["desc"] if full else None) or (" ".join(lines[1:]) if len(lines) > 1 else "")
    if dsc_raw:
        dsc = html.escape(dsc_raw[:300])
        desc_meta = (f'<meta property="og:description" content="{dsc}">\n'
                     f'<meta name="twitter:description" content="{dsc}">')
    else:
        desc_meta = ""
    page_id = pid
    url = f"{BASE}/p/{page_id}.html"
    page = PAGE.format(
        title=title, desc_meta=desc_meta, page_url=url, image=f"{BASE}/img/{pid}.jpg",
        dest=html.escape(link, quote=True), dest_js=json.dumps(link).replace("<", "\\u003c"))
    (DOCS / "p" / f"{page_id}.html").write_text(page, encoding="utf-8")
    if not full:
        add_usage(uid, 1)

    await prog.update(3, "☁️ আপলোড করা হচ্ছে...")
    try:
        await asyncio.to_thread(git_push, f"page {pid}")
    except Exception as e:
        if not is_full(uid):
            add_usage(uid, -1)
        await prog.finish("⚠️ লিংক বানানো যায়নি", h(str(e)[:200]), fast=True)
        return WAIT_PHOTO
    await prog.update(4, "প্রায় শেষ...")

    ctx.user_data.pop("pid", None)
    ctx.user_data.pop("card", None)
    final_lines = ["<b>🎉 এটাই আপনার ফাইনাল লিংক!</b>",
                   "ছবির লিংক এবং আপনার স্মার্ট লিংক এড করা হয়েছে।", "",
                   "🔗 <b>ফাইনাল লিংক</b> (ট্যাপ করলেই কপি):", code(url), "",
                   "📌 যেখানে খুশি পেস্ট করুন", "⏳ লাইভ হতে ১-২ মিনিট লাগতে পারে"]
    final_kb = IKM([[IKB("🌐 Open Link", url=url), IKB("✨ New Link", callback_data="m:new")]])
    if short_shown:                       # স্মার্ট (শর্ট) লিংক আলাদা বক্সে, ফাইনাল লিংক আলাদা বক্সে
        await prog.finish("✂️ আপনার স্মার্ট লিংক", code(short_shown), "(ট্যাপ করলে কপি হবে)")
        await say(msg, "✅ ফাইনাল লিংক রেডি", *final_lines, kb=final_kb, effect=True)
    else:
        await prog.finish("✅ ফাইনাল লিংক রেডি", *final_lines, kb=final_kb)

    r = remaining(uid)
    if r is not None:
        if r > 0:
            await say(msg, "🆓 বাকি সীমা", f"আজ আর {r}টা লিংক বাকি।")
        else:
            await say(msg, "⏳ আজকের সীমা শেষ", "আরও বানাতে প্ল্যান বেছে নিন 👇", "", *plans_lines(),
                      kb=plans_menu(uid))

    live = await asyncio.to_thread(wait_live, url)
    await msg.reply_text("🟢 লিংক লাইভ হয়েছে!" if live else "⚠️ এখনো লাইভ হয়নি, একটু পরে চেষ্টা করুন।",
                         reply_markup=main_kb(uid))
    return WAIT_PHOTO


# ================= লিংক সেভ করা (Save Link) ও মোছা (My Links) =================
async def add_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msg = update.effective_message
    if not is_full(uid) and not trial_running(uid):
        why = (f"আপনার {FREE_DAYS} দিনের ট্রায়াল শেষ।" if trial_used(uid)
               else f"লিংক সেভ করা {FREE_DAYS} দিনের ট্রায়াল বা প্রিমিয়ামে পাওয়া যায়।")
        await say(msg, "🔒 প্রিমিয়াম ফিচার 💎", why, "", *plans_lines(), kb=plans_menu(uid))
        return ConversationHandler.END
    if not is_full(uid) and len(load_links(uid)) >= FREE_LINKS:
        await say(msg, "🔒 সীমা শেষ", f"ট্রায়ালে সর্বোচ্চ {FREE_LINKS}টা লিংক সেভ করা যায়।",
                  "পুরোনোটা মুছুন বা প্রিমিয়াম নিন।", "", *plans_lines(), kb=plans_keyboard())
        return ConversationHandler.END
    await say(msg, "📌 স্মার্ট লিংক সেভ", "স্মার্ট লিংকের নাম লিখুন", "(যেমন: My Offer) ✏️", effect=EFFECT_LIKE)
    return ADD_TITLE


async def add_title(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data["new_title"] = update.message.text.strip()[:60]
    await say(update.message, "📌 স্মার্ট লিংক সেভ", "এবার আপনার স্মার্ট লিংকটা পাঠান 🔗")
    return ADD_URL


async def add_url(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    uid = update.effective_user.id
    link = (m.text or "").strip()
    if not link.startswith(("http://", "https://")):
        await say(m, "⚠️ ভুল লিংক", "লিংক https:// দিয়ে শুরু হতে হবে, আবার পাঠান।")
        return ADD_URL
    links = load_links(uid)
    links.append({"title": ctx.user_data.pop("new_title", "Link"), "url": link})
    save_links(uid, links)
    try:
        await asyncio.to_thread(git_push, "save link")
    except Exception as e:
        await say(m, "⚠️ সেভ হয়নি", h(str(e)[:200]))
        return WAIT_PHOTO
    await say(m, "✅ স্মার্ট লিংক সেভ হয়েছে", f"এখন মোট {len(links)}টা স্মার্ট লিংক আছে।")
    if ctx.user_data.get("pid"):
        await ask_link(m, uid)
        return WAIT_LINK
    await say(m, "✨ পরের ধাপ", "ছবি পাঠান 🖼️")
    return WAIT_PHOTO


async def links_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    links = load_links(update.effective_user.id)
    if not links:
        await say(msg, "🔗 My Links", "কোনো স্মার্ট লিংক সেভ নেই।", "☰ More → Save Link দিয়ে যোগ করুন।")
        return
    lines = []
    for i, l in enumerate(links):
        lines += [f"<b>{i+1}. {h(l['title'])}</b>", code(l["url"]), ""]
    kb = IKM([[IKB(f"❌ Delete {i+1}. {l['title'][:25]}", callback_data=f"del:{i}")] for i, l in enumerate(links)])
    await say(msg, "🔗 My Links", *lines[:-1], kb=kb)


async def delete_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    links = load_links(uid)
    i = int(q.data.split(":")[1])
    if i >= len(links):
        await say(q.message, "⚠️ মোছা আছে", "লিংকটা আগেই মোছা হয়েছে।")
        return
    gone = links.pop(i)
    save_links(uid, links)
    try:
        await asyncio.to_thread(git_push, "delete link")
    except Exception as e:
        await say(q.message, "⚠️ মোছা যায়নি", h(str(e)[:200]))
        return
    await say(q.message, "🗑️ মুছে ফেলা হয়েছে", h(gone["title"]))


# ================= 📦 Bulk Links (৩০ দিনের প্ল্যান, অ্যাডমিন ও অ্যাডেড ইউজার) =================
BULK_WAIT = int(os.environ.get("BULK_WAIT") or 5)     # শেষ ছবির কত সেকেন্ড পর বট নিজে এগোবে


class ChatProxy:
    """Job-এ মেসেজ অবজেক্ট থাকে না, তাই চ্যাটে পাঠানোর জন্য ছোট প্রক্সি।"""
    def __init__(self, bot, chat_id):
        self.bot, self.chat_id = bot, chat_id

    async def reply_text(self, text, **k):
        return await self.bot.send_message(self.chat_id, text, **k)


def bulk_allowed(uid):
    d = load_users()
    return (uid == ADMIN_ID or uid in d["users"]
            or (is_premium(uid) and int(d["plan"].get(str(uid), 0)) >= 30))


def _cancel_bulk_job(ctx, uid):
    try:
        for j in ctx.job_queue.get_jobs_by_name(f"bulk:{uid}"):
            j.schedule_removal()
    except Exception:
        pass


async def _clear_kb(msg):
    try:
        await msg.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


PHOTOS_KB = IKM([[IKB("✅ Done", callback_data="bk:done"), IKB("❌ Cancel", callback_data="bk:x")]])
CANCEL_KB = IKM([[IKB("❌ Cancel", callback_data="bk:x")]])
STEP_DONE = "এই ধাপ শেষ হয়ে গেছে।"


async def bulk_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not bulk_allowed(uid):
        return ConversationHandler.END           # যোগ্য না হলে কিছুই দেখায় না
    ctx.user_data["uid"] = uid
    _cancel_bulk_job(ctx, uid)
    b = {"step": "photos", "files": [], "mode": "default", "title": None, "msg": None,
         "acked": False, "late": False}
    ctx.user_data["bulk"] = b
    b["msg"] = await say(update.effective_message, "📦 BULK LINKS",
                         f"<b>ছবি পাঠান — যতগুলো ইচ্ছা</b> (সর্বোচ্চ {BULK_MAX}টা) 🖼️", "",
                         "গ্যালারি থেকে একসাথে সিলেক্ট করে পাঠান।",
                         f"শেষ ছবির {BULK_WAIT} সেকেন্ড পরে বট নিজে বুঝে এগিয়ে যাবে,",
                         "অথবা ✅ Done চাপুন।", kb=PHOTOS_KB, effect=EFFECT_FIRE)
    return BULK


async def bulk_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    uid = update.effective_user.id
    b = ctx.user_data.get("bulk")
    if not b:
        return ConversationHandler.END
    if b["step"] != "photos":
        if not b["late"]:
            b["late"] = True
            await say(m, "ℹ️ ছবি নেওয়া শেষ", "এই ব্যাচের ছবি নেওয়া শেষ হয়ে গেছে।", "নতুন ব্যাচের জন্য আবার 📦 Bulk Links চাপুন।")
        return BULK
    if m.photo:
        fid = m.photo[-1].file_id
    elif m.document and (m.document.mime_type or "").startswith("image/"):
        fid = m.document.file_id
    else:
        return BULK
    b["files"].append(fid)
    if len(b["files"]) >= BULK_MAX:                        # সর্বোচ্চ পূর্ণ, সাথে সাথে এগোয়
        _cancel_bulk_job(ctx, uid)
        return await bulk_to_title(m, ctx.user_data, uid)
    if not b["acked"]:
        b["acked"] = True
        await say(m, "📥 ছবি নেওয়া হচ্ছে", "আরও থাকলে পাঠান,", f"{BULK_WAIT} সেকেন্ড কিছু না এলে নিজে এগিয়ে যাব।")
    _cancel_bulk_job(ctx, uid)                              # প্রতি ছবিতে অপেক্ষার ঘড়ি নতুন করে শুরু
    ctx.job_queue.run_once(bulk_auto, BULK_WAIT, chat_id=m.chat_id, user_id=uid, name=f"bulk:{uid}")
    return BULK


async def bulk_auto(ctx: ContextTypes.DEFAULT_TYPE):
    """ছবি আসা থেমে গেলে নিজে থেকে পরের ধাপে যায়।"""
    uid = ctx.job.user_id
    ud = ctx.application.user_data[uid]
    b = ud.get("bulk")
    if not b or b["step"] != "photos" or not b["files"]:
        return
    await bulk_to_title(ChatProxy(ctx.bot, ctx.job.chat_id), ud, uid)


async def bulk_to_title(msg, ud, uid):
    b = ud["bulk"]
    b["step"] = "title"
    if b.get("msg"):
        await _clear_kb(b["msg"])
    bank = len(load_titles(uid))
    b["msg"] = await say(msg, "✏️ শিরোনাম", f"✅ <b>{len(b['files'])}টা ছবি</b> পাওয়া গেছে।", "",
                         "<b>সব কার্ডে যে শিরোনাম দেখাবে সেটা লিখে পাঠান,</b>", "অথবা বাটন বেছে নিন 👇", "",
                         f"🗂 Title Bank: {bank}টা শিরোনাম জমা আছে",
                         kb=IKM([[IKB("⏭ Skip (Watch Now)", callback_data="bk:t:skip"),
                                  IKB("🔀 Random Title", callback_data="bk:t:rand")],
                                 [IKB("🗂 Title Bank", callback_data="m:titles"),
                                  IKB("❌ Cancel", callback_data="bk:x")]]))
    return BULK


async def bulk_ask_desc(msg, ud, uid):
    b = ud["bulk"]
    b["step"] = "desc"
    if b.get("msg"):
        await _clear_kb(b["msg"])
    b["msg"] = await say(msg, "📝 Description", "<b>হেডলাইনের নিচের বর্ণনাটা লিখে পাঠান</b>",
                         "(সব কার্ডে একই বসবে, সর্বোচ্চ ৩০০ অক্ষর)", "", "না চাইলে Skip চাপুন 👇",
                         kb=IKM([[IKB("⏭ Skip", callback_data="bk:d:skip")], [IKB("❌ Cancel", callback_data="bk:x")]]))
    return BULK


async def bulk_ask_link(msg, ud, uid):
    b = ud["bulk"]
    b["step"] = "link"
    if b.get("msg"):
        await _clear_kb(b["msg"])
    links = load_links(uid)
    if links:
        kb = IKM([[IKB(f"🔗 {l['title'][:40]}", callback_data=f"bk:pick:{i}")] for i, l in enumerate(links)]
                 + [[IKB("❌ Cancel", callback_data="bk:x")]])
        b["msg"] = await say(msg, "🔗 স্মার্ট লিংক", "<b>আপনার স্মার্ট লিংকটি দিন</b>",
                             "অথবা সেভ করা থাকলে নিচ থেকে নির্বাচন করুন 👇", kb=kb)
    else:
        b["msg"] = await say(msg, "🔗 স্মার্ট লিংক", "<b>আপনার স্মার্ট লিংকটি দিন</b>", "",
                             "এই একটা লিংকই সব ছবির সাথে জোড়া লাগবে।", kb=CANCEL_KB)
    return BULK


async def bulk_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    b = ctx.user_data.get("bulk")
    p = q.data.split(":")
    if not b:
        await q.answer("⌛ বাটনটা পুরোনো। 📦 Bulk Links থেকে আবার শুরু করুন।", show_alert=True)
        return WAIT_PHOTO
    act = p[1]
    if act == "x":
        await q.answer()
        _cancel_bulk_job(ctx, uid)
        ctx.user_data.pop("bulk", None)
        await _clear_kb(q.message)
        await say(q.message, "❎ বাতিল", "Bulk বাতিল করা হয়েছে।")
        return WAIT_PHOTO
    if act == "done":
        if b["step"] != "photos":
            await q.answer(STEP_DONE)
            return BULK
        if not b["files"]:
            await q.answer("কমপক্ষে ১টা ছবি দিন।", show_alert=True)
            return BULK
        await q.answer()
        _cancel_bulk_job(ctx, uid)
        return await bulk_to_title(q.message, ctx.user_data, uid)
    if act == "t":
        if b["step"] != "title":
            await q.answer(STEP_DONE)
            return BULK
        await q.answer()
        b["mode"] = "rand" if p[2] == "rand" else "default"
        return await bulk_ask_desc(q.message, ctx.user_data, uid)
    if act == "d":
        if b["step"] != "desc":
            await q.answer(STEP_DONE)
            return BULK
        await q.answer()
        return await bulk_ask_link(q.message, ctx.user_data, uid)
    if act == "pick":
        if b["step"] != "link":
            await q.answer(STEP_DONE)
            return BULK
        links = load_links(uid)
        i = int(p[2])
        if i >= len(links):
            await q.answer("লিংকটা পাওয়া যায়নি।", show_alert=True)
            return BULK
        await q.answer("⏳ Working...")
        await _clear_kb(q.message)
        return await bulk_run(q.message, ctx, links[i]["url"])
    await q.answer()
    return BULK


async def bulk_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    uid = update.effective_user.id
    b = ctx.user_data.get("bulk")
    if not b:
        return ConversationHandler.END
    t = (m.text or "").strip()
    if b["step"] == "title":
        b["mode"], b["title"] = "custom", t[:300]
        return await bulk_ask_desc(m, ctx.user_data, uid)
    if b["step"] == "desc":
        b["desc"] = None if t == "-" else t[:300]
        return await bulk_ask_link(m, ctx.user_data, uid)
    if b["step"] == "link":
        if not t.startswith(("http://", "https://")):
            await say(m, "⚠️ ভুল লিংক", "লিংক https:// দিয়ে শুরু হতে হবে।", "আবার পাঠান বা বাটন চাপুন।")
            return BULK
        await _clear_kb(b["msg"]) if b.get("msg") else None
        return await bulk_run(m, ctx, t)
    if b["step"] == "photos":
        await say(m, "🖼️ ছবি পাঠান", "এখন ছবি পাঠানোর ধাপ। শেষ হলে ✅ Done চাপুন।")
    return BULK


def _chunks(lines, limit=3000):
    out, cur, size = [], [], 0
    for ln in lines:
        if size + len(ln) > limit and cur:
            out.append(cur)
            cur, size = [], 0
        cur.append(ln)
        size += len(ln) + 3
    if cur:
        out.append(cur)
    return out


async def bulk_run(msg, ctx, link):
    b = ctx.user_data.get("bulk")
    files = (b or {}).get("files") or []
    if not files:
        await say(msg, "⚠️ ছবি নেই", "আগে ছবি দিন, 📦 Bulk Links থেকে আবার শুরু করুন।")
        return WAIT_PHOTO
    b["step"] = "run"
    uid = ctx.user_data.get("uid", 0)
    total = len(files)
    await chat_action(ctx, msg, "upload_photo")
    prog = Progress(msg, f"📦 {total}টা লিংক বানানো হচ্ছে", frames=SMASH_FRAMES)
    await prog.start(0, "শুরু হচ্ছে...")

    shared = None
    if SHORTEN == "own":
        link = make_own_short(link)
        shared = link
    elif SHORTEN == "ext":
        short = await asyncio.to_thread(shorten, link)
        if short != link:
            shared = short
        link = short

    pool = load_titles(uid) if b["mode"] == "rand" else []
    if b["mode"] == "rand" and not pool:
        pool = BULK_TITLES
    urls, failed = [], 0
    dest, dest_js = html.escape(link, quote=True), json.dumps(link).replace("<", "\\u003c")
    for i, fid in enumerate(files, 1):
        try:
            pid = secrets.token_urlsafe(6).replace("-", "a").replace("_", "b")
            f = await ctx.bot.get_file(fid)
            await f.download_to_drive(DOCS / "img" / f"{pid}.jpg")
            desc_meta = ""
            if b["mode"] == "custom" and b["title"]:
                parts = b["title"].splitlines()
                title = html.escape(parts[0])
                dsc = html.escape(" ".join(parts[1:]))
                if dsc:
                    desc_meta = (f'<meta property="og:description" content="{dsc}">\n'
                                 f'<meta name="twitter:description" content="{dsc}">')
            elif b["mode"] == "rand":
                title = html.escape(secrets.choice(pool))
            else:
                title = "Watch Now"
            if b.get("desc"):
                dd = html.escape(b["desc"])
                desc_meta = (f'<meta property="og:description" content="{dd}">\n'
                             f'<meta name="twitter:description" content="{dd}">')
            url = f"{BASE}/p/{pid}.html"
            page = PAGE.format(title=title, desc_meta=desc_meta, page_url=url, image=f"{BASE}/img/{pid}.jpg",
                               dest=dest, dest_js=dest_js)
            (DOCS / "p" / f"{pid}.html").write_text(page, encoding="utf-8")
            urls.append(url)
        except Exception:
            failed += 1
        if i % 3 == 0 or i == total:
            await prog.update_pct(int(i / total * 85), f"🖼️ {i}/{total} ছবি প্রসেস হয়েছে...")

    prog.set_frames(JOIN_FRAMES)
    await prog.update_pct(92, "☁️ আপলোড করা হচ্ছে...")
    try:
        await asyncio.to_thread(git_push, f"bulk {len(urls)}")
    except Exception as e:
        b["step"] = "link"
        await prog.finish("⚠️ আপলোড হয়নি", h(str(e)[:200]), "আবার চেষ্টা করুন।", fast=True)
        return WAIT_PHOTO
    ctx.user_data.pop("bulk", None)

    head = [f"<b>🎉 {len(urls)}টা লিংক রেডি!</b>", "সব লিংকে একই স্মার্ট লিংক জোড়া আছে।"]
    if failed:
        head.append(f"⚠️ {failed}টা ছবি প্রসেস হয়নি।")
    if shared:
        head += ["", "✂️ আপনার স্মার্ট লিংক:", code(shared)]
    await prog.finish("✅ BULK সম্পন্ন", *head)

    lines = [f"<b>{n}.</b> {code(u)}" for n, u in enumerate(urls, 1)]
    for idx, part in enumerate(_chunks(lines)):
        await say(msg, "🔗 ফাইনাল লিংক (ট্যাপ করলেই কপি)", *part, effect=(idx == 0))
    try:
        data = "\n".join(f"{n}. {u}" for n, u in enumerate(urls, 1)).encode("utf-8")
        await ctx.bot.send_document(msg.chat_id, document=data, filename="bulk-links.txt",
                                    caption="📄 সব লিংক এক ফাইলে")
    except Exception:
        pass
    if urls:
        live = await asyncio.to_thread(wait_live, urls[-1])
        await msg.reply_text("🟢 লিংকগুলো লাইভ হয়েছে!" if live else "⏳ লিংক লাইভ হতে আরেকটু সময় লাগছে।",
                             reply_markup=main_kb(uid))
    return WAIT_PHOTO


# ================= 🗂 Title Bank (নিজের শিরোনামের তালিকা, Bulk-এর Random Title এখান থেকে নেয়) =================
TITLE_MAX, TITLE_LEN = 300, 80


def _titles_all():
    try:
        return json.loads(TITLES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def load_titles(uid):
    return list(_titles_all().get(str(uid), []))


def save_titles(uid, items):
    d = _titles_all()
    d[str(uid)] = items[:TITLE_MAX]
    TITLES_FILE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def parse_titles(text):
    seen, out = set(), []
    for ln in text.replace("\r", "").split("\n"):
        t = ln.strip()[:TITLE_LEN]
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def bank_view(uid):
    items = load_titles(uid)
    lines = [f"মোট: <b>{len(items)}</b>টা শিরোনাম (সর্বোচ্চ {TITLE_MAX})", ""]
    if items:
        lines += [f"• {h(t)}" for t in items[:6]]
        if len(items) > 6:
            lines.append(f"… আরও {len(items) - 6}টা")
    else:
        lines.append("এখনো কিছু জমা নেই।")
    lines += ["", "Bulk-এ 🔀 Random Title চাপলে এখান থেকে", "এলোমেলোভাবে বসবে, আর লিখতে হবে না।", "",
              "প্রতি লাইনে একটা শিরোনাম লিখে পাঠান,", "অথবা .txt ফাইল পাঠান।"]
    kb = IKM([[IKB("➕ Add Titles", callback_data="tb:add"), IKB("📋 Show All", callback_data="tb:show")],
              [IKB("🗑 Clear All", callback_data="tb:clear"), IKB("✖ Close", callback_data="tb:close")]])
    return "🗂 TITLE BANK", lines, kb


async def tb_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    if not bulk_allowed(uid):
        await q.answer()
        return
    await q.answer()
    act = q.data.split(":")[1]
    if act == "add":
        ctx.user_data["await_titles"] = True
        await render(q, "➕ শিরোনাম যোগ", ["প্রতি লাইনে একটা করে শিরোনাম লিখে পাঠান,", "অথবা .txt ফাইল পাঠান।",
                                         f"(একটা শিরোনাম সর্বোচ্চ {TITLE_LEN} অক্ষর)"],
                     IKM([[IKB("⬅ Back", callback_data="tb:back")]]))
    elif act == "show":
        items = load_titles(uid)
        lines = [f"{n}. {h(t)}" for n, t in enumerate(items[:60], 1)] or ["এখনো কিছু জমা নেই।"]
        if len(items) > 60:
            lines.append(f"… আরও {len(items) - 60}টা")
        await render(q, "📋 সব শিরোনাম", lines, IKM([[IKB("⬅ Back", callback_data="tb:back")]]))
    elif act == "clear":
        await render(q, "⚠️ নিশ্চিত করুন", [f"{len(load_titles(uid))}টা শিরোনামই মুছে ফেলবেন?"],
                     IKM([[IKB("✅ Yes, Clear", callback_data="tb:clearyes"), IKB("❌ Cancel", callback_data="tb:back")]]))
    elif act == "clearyes":
        save_titles(uid, [])
        try:
            await asyncio.to_thread(git_push, "titles clear")
        except Exception:
            pass
        await render(q, *bank_view(uid))
    elif act == "back":
        ctx.user_data.pop("await_titles", None)
        await render(q, *bank_view(uid))
    elif act == "close":
        ctx.user_data.pop("await_titles", None)
        try:
            await q.message.delete()
        except Exception:
            await _clear_kb(q.message)


async def titles_input(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Title Bank-এ টেক্সট বা .txt ফাইল থেকে শিরোনাম যোগ করে।"""
    m = update.message
    uid = update.effective_user.id
    text = None
    if m.document:
        d = m.document
        if (d.file_name or "").lower().endswith(".txt") and (d.file_size or 0) <= 300_000:
            f = await ctx.bot.get_file(d.file_id)
            text = bytes(await f.download_as_bytearray()).decode("utf-8", "ignore")
        else:
            await say(m, "⚠️ ফাইল ঠিক নয়", "শুধু ছোট .txt ফাইল পাঠান (প্রতি লাইনে একটা শিরোনাম)।")
            raise ApplicationHandlerStop
    elif m.text:
        text = m.text
    else:
        return
    ctx.user_data.pop("await_titles", None)
    cur = load_titles(uid)
    have = set(cur)
    merged = (cur + [t for t in parse_titles(text) if t not in have])[:TITLE_MAX]
    added = len(merged) - len(cur)
    save_titles(uid, merged)
    try:
        await asyncio.to_thread(git_push, "titles")
    except Exception:
        pass
    title, lines, kb = bank_view(uid)
    await say(m, "✅ Title Bank আপডেট", f"নতুন যোগ হয়েছে: <b>{added}</b>টা", *([] if added else ["(নতুন কিছু ছিল না বা সীমা পূর্ণ)"]),
              "", *lines, kb=kb)
    raise ApplicationHandlerStop


async def cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    await say(update.effective_message, "❎ বাতিল", "নতুন করতে ছবি পাঠান 🖼️")
    return WAIT_PHOTO


# ================= পেমেন্ট =================
async def plan_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    days = int(q.data.split(":")[1])
    name, usd, stars = PLANS[days]
    rows = [[IKB(f"⭐ Pay with Stars ({stars})", callback_data=f"star:{days}")]]
    for key, (label, value) in METHODS.items():
        if value:
            rows.append([IKB(label, callback_data=f"pay:{key}:{days}")])
    await say(q.message, f"{ICON[days]} {name}", f"মূল্য: ${usd} (৳{bdt(days)})", "", "পেমেন্টের পদ্ধতি বেছে নিন 👇",
              kb=IKM(rows))


async def star_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    days = int(q.data.split(":")[1])
    name, usd, stars = PLANS[days]
    await ctx.bot.send_invoice(
        chat_id=q.message.chat_id, title=f"Premium {PLAN_EN[days]}",
        description=f"Premium access — {PLAN_EN[days]} (${usd})", payload=f"prem:{days}",
        provider_token="", currency="XTR", prices=[LabeledPrice(f"Premium {PLAN_EN[days]}", stars)])


async def precheckout(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.pre_checkout_query.answer(ok=True)


async def paid(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    p = update.message.successful_payment
    uid = update.effective_user.id
    days = int(p.invoice_payload.split(":")[1])
    new = grant_premium(uid, days)
    try:
        await asyncio.to_thread(git_push, f"premium {uid}")
    except Exception:
        pass
    await say(update.message, "🎉 পেমেন্ট সফল!", f"প্রিমিয়াম চালু, মেয়াদ {fmt(new)} পর্যন্ত।", "", "এখন ছবি পাঠিয়ে শুরু করুন 🖼️",
              effect=True)
    await update.message.reply_text("⌨️ মেনু আপডেট", reply_markup=main_kb(uid))
    u = update.effective_user
    handle = f"@{u.username}" if u.username else "—"
    receipt = box("🧾 STARS PAYMENT — ✅ AUTO-APPROVED", f"👤 {h(u.full_name)}", f"🆔 {code(uid)}  {h(handle)}",
                  f"📦 {h(PLANS[days][0])} — {p.total_amount} ⭐", f"🔖 {code(p.telegram_payment_charge_id)}", "",
                  f"📅 মেয়াদ: {h(fmt(new))}")
    await post_to_channel(ctx, receipt)


def pay_lines(method, days):
    name, usd, _ = PLANS[days]
    if method == "binance":
        body = [f"Pay ID: {code(BINANCE_ID)}", f"পরিমাণ: {usd} USDT (${usd})", "",
                "Binance অ্যাপে Pay → Send → Pay ID দিয়ে পরিমাণটা পাঠান।", "",
                "পাঠানোর পর Order ID অথবা স্ক্রিনশট এখানে পাঠান।"]
    else:
        number = METHODS[method][1]
        body = [f"নম্বর: {code(number)}", f"পরিমাণ: ৳{bdt(days)}", "",
                "টাকা পাঠিয়ে TrxID অথবা স্ক্রিনশট এখানে পাঠান।"]
    return body + ["", "✅ অ্যাডমিন যাচাই করে অনুমোদন দিলেই প্রিমিয়াম নিজে থেকে চালু হবে।",
                   f"📩 পেমেন্টের পর অ্যাডমিনকে মেসেজ দিন: {h(ADMIN_USERNAME)}", "(বাতিল করতে /cancel)"]


async def pay_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    _, method, days = q.data.split(":")
    days = int(days)
    if method not in METHODS or not METHODS[method][1]:
        await say(q.message, "⚠️ পদ্ধতি চালু নেই", "এই পদ্ধতি এখনো চালু হয়নি।", f"অ্যাডমিনকে মেসেজ দিন: {h(ADMIN_USERNAME)}",
                  "পেমেন্ট করার পর তিনি অ্যাড করে দেবেন।")
        return
    ctx.user_data["await_proof"] = {"days": days, "method": method}
    await say(q.message, f"{METHODS[method][0]} — {PLANS[days][0]}", *pay_lines(method, days))


def explain_error(e):
    t = str(e)
    if "chat not found" in t.lower():
        return "চ্যানেল পাওয়া যায়নি — ID ভুল (সাধারণত -100 দিয়ে শুরু), অথবা বট চ্যানেলে নেই।"
    if "not enough rights" in t.lower() or "forbidden" in t.lower():
        return "বটের অনুমতি নেই — চ্যানেলের Administrators থেকে বটকে 'Post Messages' অনুমতি দিন।"
    return t[:150]


async def channel_status(bot):
    """ইনভয়েস চ্যানেল ঠিক আছে কিনা পরীক্ষা করে।"""
    if not PAY_CHANNEL:
        return "❌ PAY_CHANNEL_ID সেট করা নেই"
    try:
        chat = await bot.get_chat(PAY_CHANNEL)
        me = await bot.get_me()
        mem = await bot.get_chat_member(PAY_CHANNEL, me.id)
        if mem.status not in ("administrator", "creator"):
            return "❌ বট চ্যানেলের অ্যাডমিন নয়"
        if getattr(mem, "can_post_messages", True) is False:
            return "❌ বটের 'Post Messages' অনুমতি নেই"
        return f"✅ {chat.title or chat.id}"
    except Exception as e:
        return "❌ " + explain_error(e)


async def post_to_channel(ctx, text, photo_id=None, doc_id=None, kb=None):
    """ইনভয়েস শুধু ইনভয়েস চ্যানেলে যায়। চ্যানেল সেট না থাকলেই কেবল অ্যাডমিনের ইনবক্সে যায়।
    সফল হলে True, ব্যর্থ হলে অ্যাডমিনকে কারণ জানিয়ে False।"""
    target = PAY_CHANNEL or ADMIN_ID
    try:
        if photo_id:
            await ctx.bot.send_photo(target, photo_id, caption=text, parse_mode="HTML", reply_markup=kb)
        elif doc_id:
            await ctx.bot.send_document(target, doc_id, caption=text, parse_mode="HTML", reply_markup=kb)
        else:
            await ctx.bot.send_message(target, text, parse_mode="HTML", reply_markup=kb,
                                       disable_web_page_preview=True)
        if not PAY_CHANNEL:
            await notify(ctx, ADMIN_ID, "ℹ️ ইনভয়েস চ্যানেল সেট নেই",
                         "ইনভয়েস আপনার ইনবক্সে এসেছে।", "চ্যানেলে পাঠাতে Secrets-এ PAY_CHANNEL_ID দিন।")
        return True
    except Exception as e:
        if PAY_CHANNEL:
            await notify(ctx, ADMIN_ID, "⚠️ ইনভয়েস চ্যানেলে যায়নি",
                         f"চ্যানেল ID: {code(PAY_CHANNEL)}", h(explain_error(e)),
                         "এই ইনভয়েস কোথাও জমা হয়নি, ইউজারকে আপনার কাছে মেসেজ দিতে বলা হয়েছে।")
            return False
        raise


async def send_proof(update: Update, ctx: ContextTypes.DEFAULT_TYPE, info):
    m = update.message
    u = update.effective_user
    days, method = info["days"], info["method"]
    name, usd, _ = PLANS[days]
    inv = f"INV{u.id}_{secrets.randbelow(90000) + 10000}"
    handle = f"@{u.username}" if u.username else "—"
    lines = [f"🤖 Bot: {h(BOT_NAME)}", f"👤 {h(u.full_name)}", f"🆔 {code(u.id)}  {h(handle)}",
             f"📦 {h(name)} — ${usd} (৳{bdt(days)})", f"💳 {h(METHODS[method][0])}"]
    photo_id = doc_id = None
    if m.photo:
        photo_id = m.photo[-1].file_id
        lines.append("🖼️ প্রুফ: স্ক্রিনশট (ওপরে)")
    elif m.document:
        doc_id = m.document.file_id
        lines.append("📎 প্রুফ: ফাইল (ওপরে)")
    else:
        lines.append(f"🔖 TrxID/Order ID: {code((m.text or '').strip()[:200])}")
    lines += ["", f"🕒 {h(now().strftime('%d %b %Y %H:%M'))} UTC", "⏳ <b>PENDING</b>"]
    kb = IKM([[IKB("✅ Approve", callback_data=f"ap:{u.id}:{days}:{inv}"),
               IKB("❌ Reject", callback_data=f"rj:{u.id}:{inv}")]])
    ok = await post_to_channel(ctx, box(f"🧾 INVOICE {inv}", *lines), photo_id, doc_id, kb)
    if ok:
        await say(m, "🧾 ইনভয়েস তৈরি হয়েছে", f"ইনভয়েস নম্বর: {code(inv)}", "অ্যাডমিনের কাছে পাঠানো হয়েছে।",
                  "অনুমোদন হলেই প্রিমিয়াম চালু হবে, আমি জানিয়ে দেব।", "",
                  f"দেরি হলে অ্যাডমিনকে মেসেজ দিন: {h(ADMIN_USERNAME)}")
    else:
        await say(m, "⚠️ ইনভয়েস জমা হয়নি", "কারিগরি সমস্যায় ইনভয়েস জমা দেওয়া যায়নি।",
                  f"অনুগ্রহ করে পেমেন্টের স্ক্রিনশটসহ অ্যাডমিনকে মেসেজ দিন: {h(ADMIN_USERNAME)}")


async def proof_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    info = ctx.user_data.pop("await_proof", None)
    if info:
        await send_proof(update, ctx, info)


async def decide_edit(q, status_html):
    """ইনভয়েস মেসেজের বাটন সরিয়ে নিচে ফলাফল লিখে দেয়।"""
    msg = q.message
    try:
        if msg.photo or msg.document:
            base = msg.caption_html or ""
            await q.edit_message_caption(caption=(base + "\n\n" + status_html)[:1024], parse_mode="HTML",
                                         reply_markup=None)
        else:
            base = msg.text_html or ""
            await q.edit_message_text((base + "\n\n" + status_html)[:4000], parse_mode="HTML",
                                      reply_markup=None, disable_web_page_preview=True)
    except Exception:
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass


async def approve_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q.from_user.id != ADMIN_ID:
        await q.answer("⛔ শুধু অ্যাডমিন Approve করতে পারবেন।", show_alert=True)
        return
    parts = q.data.split(":")                      # ap:uid:days:inv
    uid, days = int(parts[1]), int(parts[2])
    inv = parts[3] if len(parts) > 3 else f"old{uid}{days}{q.message.message_id}"
    if invoice_state(inv):
        await q.answer("এই ইনভয়েস আগেই প্রসেস হয়েছে।", show_alert=True)
        await decide_edit(q, f"ℹ️ আগেই প্রসেস হয়েছে ({h(invoice_state(inv))})")
        return
    await q.answer("⏳ প্রিমিয়াম চালু হচ্ছে...")
    new = grant_premium(uid, days)
    mark_invoice(inv, "approved")
    try:
        await asyncio.to_thread(git_push, f"premium {uid}")
    except Exception:
        pass
    await decide_edit(q, f"✅ <b>APPROVED</b> — মেয়াদ {h(fmt(new))} পর্যন্ত")
    await notify(ctx, uid, "🎉 প্রিমিয়াম চালু!", f"ইনভয়েস: {code(inv)}", f"মেয়াদ {fmt(new)} পর্যন্ত।",
                 "ছবি পাঠিয়ে শুরু করুন 🖼️", effect=True)


async def reject_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q.from_user.id != ADMIN_ID:
        await q.answer("⛔ শুধু অ্যাডমিন Reject করতে পারবেন।", show_alert=True)
        return
    parts = q.data.split(":")                      # rj:uid:inv
    uid = int(parts[1])
    inv = parts[2] if len(parts) > 2 else f"oldrj{uid}{q.message.message_id}"
    if invoice_state(inv):
        await q.answer("এই ইনভয়েস আগেই প্রসেস হয়েছে।", show_alert=True)
        await decide_edit(q, f"ℹ️ আগেই প্রসেস হয়েছে ({h(invoice_state(inv))})")
        return
    await q.answer("❌ বাতিল করা হচ্ছে...")
    mark_invoice(inv, "rejected")
    try:
        await asyncio.to_thread(git_push, f"reject {inv}")
    except Exception:
        pass
    await decide_edit(q, "❌ <b>REJECTED</b>")
    await notify(ctx, uid, "❌ পেমেন্ট যাচাই হয়নি", f"ইনভয়েস: {code(inv)}", "আপনার পেমেন্ট যাচাই করা যায়নি।",
                 f"অ্যাডমিনের সাথে যোগাযোগ করুন: {h(ADMIN_USERNAME)}")


# ================= অ্যাডমিন প্যানেল (সবকিছু বাটনে) =================
PAGE_SIZE = 8
CATS = [("free", "🆓 Free"), ("trial", "🎁 Trial"), ("premium", "💎 Premium"),
        ("paused", "⏸ Paused"), ("added", "✅ Added"), ("blocked", "⛔ Blocked")]
CAT_LABEL = dict(CATS)


def member_name(uid):
    return (load_members().get(str(uid)) or {}).get("name") or "—"


def category(uid):
    if is_blocked(uid):
        return "blocked"
    d = load_users()
    if uid in d["users"]:
        return "added"
    if is_premium(uid):
        return "premium"
    if str(uid) in d["paused"]:
        return "paused"
    if trial_running(uid):
        return "trial"
    return "free"


def all_user_ids():
    d = load_users()
    ids = {int(k) for k in load_members()} | set(d["users"]) | {int(k) for k in d["premium"]} \
        | {int(k) for k in d["paused"]}
    ids.discard(ADMIN_ID)
    return sorted(ids)


def category_counts():
    c = {k: 0 for k, _ in CATS}
    for i in all_user_ids():
        c[category(i)] += 1
    return c


def fdate(s):
    try:
        return datetime.fromisoformat(s).strftime("%d %b %Y")
    except Exception:
        return "—"


def status_text(uid):
    cat = category(uid)
    d = load_users()
    if cat == "blocked":
        return "⛔ ব্লক করা"
    if cat == "added":
        return "✅ অ্যাডেড ইউজার — সীমাহীন"
    if cat == "premium":
        return f"💎 প্রিমিয়াম — {fmt(premium_until(uid))} পর্যন্ত"
    if cat == "paused":
        return f"⏸ প্রিমিয়াম বন্ধ (ফিরিয়ে দিলে {days_txt(d['paused'][str(uid)])} পাবে)"
    if cat == "trial":
        return f"🎁 ট্রায়াল — {days_left(uid)} দিন বাকি"
    return "🆓 ফ্রি" + (" (ট্রায়াল শেষ)" if trial_used(uid) else "")


def panel_home():
    c = category_counts()
    lines = [f"👥 মোট ইউজার: <b>{sum(c.values())}</b>", "",
             f"🆓 ফ্রি: {c['free']}   🎁 ট্রায়াল: {c['trial']}",
             f"💎 প্রিমিয়াম: {c['premium']}   ⏸ বন্ধ: {c['paused']}",
             f"✅ অ্যাডেড: {c['added']}   ⛔ ব্লক: {c['blocked']}", "",
             "নিচের বাটন থেকে বেছে নিন 👇"]
    kb = IKM([
        [IKB("👥 Users", callback_data="a:users"), IKB("📊 Stats", callback_data="a:stats")],
        [IKB("➕ Add User", callback_data="a:add"), IKB("🔎 Find User", callback_data="a:find")],
        [IKB("📢 Broadcast", callback_data="a:bc"), IKB("💳 Invoice Channel", callback_data="a:chan")],
        [IKB("💲 Prices", callback_data="a:prices"), IKB("ℹ️ Help", callback_data="a:help")],
        [IKB("🛑 Stop Bot", callback_data="a:stop")],
    ])
    return "🛠 ADMIN PANEL", lines, kb


def prices_view():
    st = load_settings()
    lines = [f"💵 ডলার রেট: ১ $ = ৳{_num(st['rate'])}",
             f"💎 {h(PLANS[15][0])}: ${PLANS[15][1]} (৳{bdt(15)} · {PLANS[15][2]} ⭐)",
             f"👑 {h(PLANS[30][0])}: ${PLANS[30][1]} (৳{bdt(30)} · {PLANS[30][2]} ⭐)",
             f"⭐ ১ $ = {_num(st['spu'])} Stars", "",
             "➖ ➕ চেপে বাড়ান বা কমান,", "অথবা মাঝের বাটন চেপে সংখ্যা লিখে পাঠান।",
             "পরিবর্তন সাথে সাথে সবার জন্য কার্যকর হয়।"]

    def row(key, label, val):
        step = _num(STEPS[key])
        return [IKB(f"➖ {step}", callback_data=f"a:pr:{key}:-{step}"),
                IKB(f"{label} {val} ✏️", callback_data=f"a:prset:{key}"),
                IKB(f"➕ {step}", callback_data=f"a:pr:{key}:{step}")]
    kb = IKM([
        row("rate", "💵 Rate ৳", _num(st["rate"])),
        row("p15", "💎 15 Days $", PLANS[15][1]),
        row("p30", "👑 1 Month $", PLANS[30][1]),
        row("spu", "⭐ Stars/$", _num(st["spu"])),
        [IKB("⬅ Panel", callback_data="a:home")],
    ])
    return "💲 PRICES", lines, kb


def stats_view():
    c = category_counts()
    total_links = sum(v.get("count", 0) for v in _usage().values() if v.get("date") == today())
    lines = [f"👥 মোট ইউজার: {sum(c.values())}", f"🆓 ফ্রি: {c['free']}", f"🎁 ট্রায়াল: {c['trial']}",
             f"💎 প্রিমিয়াম: {c['premium']}", f"⏸ প্রিমিয়াম বন্ধ: {c['paused']}",
             f"✅ অ্যাডেড (সীমাহীন): {c['added']}", f"⛔ ব্লক: {c['blocked']}", "",
             f"🔗 আজ ফ্রি/ট্রায়াল ইউজারদের বানানো লিংক: {total_links}", "",
             f"⚙️ ফ্রি: দিনে {PUBLIC_DAILY}টা · ট্রায়াল {FREE_DAYS} দিন: দিনে {FREE_DAILY}টা, {FREE_LINKS}টা সেভ",
             f"💎 ১৫ দিন ${PLANS[15][1]} (৳{bdt(15)}) · 👑 ১ মাস ${PLANS[30][1]} (৳{bdt(30)})"]
    return "📊 STATS", lines, IKM([[IKB("⬅ Panel", callback_data="a:home")]])


def users_view():
    c = category_counts()
    lines = [f"{label}: <b>{c[k]}</b> জন" for k, label in CATS] + ["", "কোন তালিকা দেখবেন? 👇"]
    rows, row = [], []
    for k, label in CATS:
        row.append(IKB(f"{label} ({c[k]})", callback_data=f"a:ls:{k}:0"))
        if len(row) == 2:
            rows.append(row); row = []
    if row:
        rows.append(row)
    rows.append([IKB("⬅ Panel", callback_data="a:home")])
    return "👥 USERS", lines, IKM(rows)


def list_view(cat, page):
    ids = [i for i in all_user_ids() if category(i) == cat]
    total = len(ids)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 0), pages - 1)
    chunk = ids[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    lines = [f"মোট: {total} জন · পেজ {page + 1}/{pages}", ""]
    if not chunk:
        lines.append("এই তালিকায় কেউ নেই।")
    for n, i in enumerate(chunk, start=page * PAGE_SIZE + 1):
        extra = ""
        if cat == "premium":
            extra = f" · {h(fdate(load_users()['premium'].get(str(i), '')))} পর্যন্ত"
        lines.append(f"{n}. {h(member_name(i)[:25])} — {code(i)}{extra}")
    rows = [[IKB(f"👤 {member_name(i)[:18]} · {i}", callback_data=f"a:u:{i}")] for i in chunk]
    nav = []
    if page > 0:
        nav.append(IKB("◀ Prev", callback_data=f"a:ls:{cat}:{page - 1}"))
    if page < pages - 1:
        nav.append(IKB("Next ▶", callback_data=f"a:ls:{cat}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([IKB("⬅ Back", callback_data="a:users")])
    return f"{CAT_LABEL[cat]} LIST", lines, IKM(rows)


def user_view(uid):
    d = load_users()
    mem = load_members().get(str(uid)) or {}
    handle = f"@{mem['username']}" if mem.get("username") else "—"
    cat = category(uid)
    lines = [f"👤 {h(mem.get('name') or '—')}", f"🆔 {code(uid)}  {h(handle)}", f"📌 {h(status_text(uid))}",
             f"📦 Bulk: {'✅' if bulk_allowed(uid) else '—'}", f"📅 জয়েন: {h(fdate(mem.get('first', '')))}", f"👁 শেষ দেখা: {h(fdate(mem.get('last', '')))}"]
    rows = []
    rows.append([IKB("✅ Unblock", callback_data=f"a:d:unblock:{uid}")] if cat == "blocked"
                else [IKB("⛔ Block", callback_data=f"a:d:block:{uid}")])
    rows.append([IKB("🗑 Remove Unlimited Access", callback_data=f"a:d:remove:{uid}")] if uid in d["users"]
                else [IKB("✅ Add (Unlimited)", callback_data=f"a:d:add:{uid}")])
    if is_premium(uid):
        rows.append([IKB("⏸ Suspend Premium", callback_data=f"a:d:suspend:{uid}")])
    if str(uid) in d["paused"]:
        rows.append([IKB(f"▶️ Restore Premium ({days_txt(d['paused'][str(uid)])})", callback_data=f"a:d:restore:{uid}")])
    rows.append([IKB("💎 +15 Days", callback_data=f"a:d:g15:{uid}"), IKB("👑 +30 Days", callback_data=f"a:d:g30:{uid}")])
    rows.append([IKB("🗑 Delete Data", callback_data=f"a:cf:delete:{uid}")])
    rows.append([IKB("⬅ Back", callback_data=f"a:ls:{cat}:0")])
    return "👤 USER", lines, IKM(rows)


async def render(q, title, lines, kb):
    """একই মেসেজ এডিট করে দেখায় (মেসেজ জমে না)।"""
    try:
        await q.message.edit_text(box(title, *lines), parse_mode="HTML", reply_markup=kb,
                                  disable_web_page_preview=True)
    except Exception as e:
        if "not modified" in str(e).lower():
            return
        await say(q.message, title, *lines, kb=kb)


async def admin_do(ctx, action, uid, days=None):
    """একটা অ্যাডমিন কাজ করে, ইউজারকে নোটিস পাঠায়, ফলাফলের লাইন ফেরত দেয়।"""
    if uid == ADMIN_ID:
        return ["⚠️ অ্যাডমিনের উপর এই কাজ করা যায় না।"]
    d = load_users()
    name = h(member_name(uid))
    sup = f"সাপোর্ট: {h(ADMIN_USERNAME)}"
    if action == "add":
        if uid in d["users"]:
            return [f"ℹ️ {name} ({uid}) আগেই যোগ করা আছে।"]
        d["users"].append(uid)
        save_users(d)
        res = [f"✅ ইউজার যোগ হয়েছে: {name}", f"🆔 {code(uid)}", "সীমাহীন অ্যাক্সেস চালু।"]
        await notify(ctx, uid, "✅ অ্যাক্সেস চালু", "আপনাকে সীমাহীন অ্যাক্সেস দেওয়া হয়েছে।", "/start চাপুন।", effect=True)
    elif action == "remove":
        if uid not in d["users"]:
            return [f"ℹ️ {name} ({uid}) অ্যাডেড তালিকায় নেই।"]
        d["users"] = [x for x in d["users"] if x != uid]
        save_users(d)
        res = [f"🗑 সীমাহীন অ্যাক্সেস সরানো হয়েছে: {name}", f"🆔 {code(uid)}"]
        await notify(ctx, uid, "⛔ অ্যাক্সেস বন্ধ", "আপনার সীমাহীন অ্যাক্সেস বন্ধ করা হয়েছে।", sup)
    elif action == "suspend":
        secs = suspend_premium(uid)
        if secs is None:
            return [f"ℹ️ {name} ({uid})-এর চালু প্রিমিয়াম নেই।"]
        res = [f"⏸ প্রিমিয়াম বন্ধ করা হয়েছে: {name}", f"ফিরিয়ে দিলে বাকি {days_txt(secs)} পাবে।"]
        await notify(ctx, uid, "⏸ প্রিমিয়াম বন্ধ", "আপনার প্রিমিয়াম সাময়িক বন্ধ করা হয়েছে।",
                     f"ফিরিয়ে দিলে বাকি {days_txt(secs)} পাবেন।", sup)
    elif action == "restore":
        r = restore_premium(uid)
        if r is None:
            return [f"ℹ️ {name} ({uid})-এর বন্ধ করা প্রিমিয়াম নেই।"]
        new, secs = r
        res = [f"▶️ প্রিমিয়াম ফিরিয়ে দেওয়া হয়েছে: {name}", f"বাকি {days_txt(secs)}, মেয়াদ {h(fmt(new))}"]
        await notify(ctx, uid, "▶️ প্রিমিয়াম ফিরে এসেছে", f"আপনার বাকি {days_txt(secs)} আবার চালু হয়েছে।",
                     f"মেয়াদ {fmt(new)} পর্যন্ত।", effect=True)
    elif action == "grant":
        new = grant_premium(uid, days)
        res = [f"💎 প্রিমিয়াম দেওয়া হয়েছে: {name}", f"+{days} দিন, মেয়াদ {h(fmt(new))}"]
        await notify(ctx, uid, "💎 প্রিমিয়াম চালু", f"{days} দিন যোগ হয়েছে।", f"মেয়াদ {fmt(new)} পর্যন্ত।", effect=True)
    elif action == "block":
        set_blocked(uid, True)
        res = [f"⛔ ব্লক করা হয়েছে: {name}", f"🆔 {code(uid)}"]
        await notify(ctx, uid, "⛔ আপনাকে ব্লক করা হয়েছে", "আপনি এখন বট ব্যবহার করতে পারবেন না।",
                     f"প্রয়োজনে সাপোর্টে কথা বলুন: {h(ADMIN_USERNAME)}")
    elif action == "unblock":
        set_blocked(uid, False)
        res = [f"✅ আনব্লক করা হয়েছে: {name}", f"🆔 {code(uid)}"]
        await notify(ctx, uid, "✅ আনব্লক করা হয়েছে", "আপনার ব্লক খুলে দেওয়া হয়েছে।", "/start চাপুন।")
    elif action == "delete":
        wipe_user(uid)
        res = [f"🗑 ডেটা মুছে ফেলা হয়েছে: {name}", f"🆔 {code(uid)}"]
        await notify(ctx, uid, "🗑 ডেটা মুছে ফেলা হয়েছে", "আপনার সব ডেটা মুছে ফেলা হয়েছে।", sup)
    else:
        return ["⚠️ অজানা কাজ"]
    try:
        await asyncio.to_thread(git_push, f"admin {action} {uid}")
    except Exception:
        res.append("⚠️ GitHub-এ সেভ হয়নি, একটু পরে আবার চেষ্টা করুন।")
    return res


async def admin_panel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await say(update.effective_message, "⛔ অনুমতি নেই", "এটা শুধু অ্যাডমিনের জন্য।")
        return
    ctx.user_data.pop("await_admin", None)
    title, lines, kb = panel_home()
    await say(update.effective_message, title, *lines, kb=kb)


HELP_LINES = [
    "সবকিছু /admin প্যানেলের বাটনেই আছে। চাইলে টাইপ করেও চালাতে পারেন:",
    "",
    "/adduser ID — সীমাহীন ইউজার যোগ",
    "/removeuser ID — সীমাহীন অ্যাক্সেস সরানো",
    "/grant ID দিন — প্রিমিয়াম দেওয়া",
    "/revoke ID — প্রিমিয়াম বন্ধ (বাকি দিন জমা থাকে)",
    "/restore ID — বন্ধ প্রিমিয়াম ফিরিয়ে দেওয়া",
    "/block ID — ব্লক · /unblock ID — আনব্লক",
    "/users — ইউজার তালিকা",
    "/bulk — 📦 Bulk Links (৩০ দিনের প্ল্যান/অ্যাডেড ইউজার/অ্যাডমিন)",
    "/prices — ডলার রেট ও প্যাকেজ দাম (বাটনে বাড়ানো/কমানো)",
    "/setrate 130 — ডলার রেট বদলানো",
    "/setprice 15 1.5 — ১৫ দিনের দাম ($) বদলানো",
    "/testchannel — ইনভয়েস চ্যানেল পরীক্ষা",
    "/stop — বট বন্ধ",
    "",
    "প্রতিটা কাজের পর ইউজার নিজে নোটিস পায়।",
]


async def admin_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q.from_user.id != ADMIN_ID:
        await q.answer("⛔ শুধু অ্যাডমিন", show_alert=True)
        return
    p = q.data.split(":")
    cmd = p[1]
    await q.answer({"users": "👥 ইউজার লোড হচ্ছে...", "stats": "📊 হিসাব করছি...", "prices": "💲 দাম আনছি...",
                    "chan": "💳 চ্যানেল চেক হচ্ছে...", "bcgo": "📢 পাঠানো শুরু..."}.get(cmd, "⏳"))
    back = IKM([[IKB("⬅ Panel", callback_data="a:home")]])
    if cmd == "home":
        ctx.user_data.pop("await_admin", None)
        await render(q, *panel_home())
    elif cmd == "stats":
        await render(q, *stats_view())
    elif cmd == "prices":
        ctx.user_data.pop("await_admin", None)
        await render(q, *prices_view())
    elif cmd == "pr":                       # ➖ ➕ বাটন
        key, delta = p[2], float(p[3])
        try:
            set_setting(key, float(load_settings()[key]) + delta)
            await asyncio.to_thread(git_push, f"settings {key}")
        except ValueError as e:
            await q.answer(str(e), show_alert=True)
        except Exception:
            pass
        await render(q, *prices_view())
    elif cmd == "prset":                    # সংখ্যা লিখে বসানো
        ctx.user_data["await_admin"] = "set:" + p[2]
        names = {"rate": "ডলার রেট (১ $ = কত টাকা)", "p15": "১৫ দিনের দাম (ডলারে)",
                 "p30": "১ মাসের দাম (ডলারে)", "spu": "১ $-এ কত Stars"}
        await render(q, "✏️ নতুন মান", [f"{names[p[2]]}", f"এখন: {_num(load_settings()[p[2]])}", "",
                                        "নতুন সংখ্যাটা লিখে পাঠান 👇"],
                     IKM([[IKB("⬅ Prices", callback_data="a:prices")]]))
    elif cmd == "users":
        await render(q, *users_view())
    elif cmd == "ls":
        await render(q, *list_view(p[2], int(p[3])))
    elif cmd == "u":
        await render(q, *user_view(int(p[2])))
    elif cmd == "d":
        act, uid = p[2], int(p[3])
        res = await (admin_do(ctx, "grant", uid, 15) if act == "g15" else
                     admin_do(ctx, "grant", uid, 30) if act == "g30" else admin_do(ctx, act, uid))
        if act == "delete":
            title, lines, kb = users_view()
            await render(q, "✅ সম্পন্ন", [*res, "", *lines], kb)
        else:
            title, lines, kb = user_view(uid)
            await render(q, title, [*res, "", *lines], kb)
    elif cmd == "cf":
        uid = int(p[3])
        await render(q, "⚠️ নিশ্চিত করুন", [f"{h(member_name(uid))} — {code(uid)}", "এর সব ডেটা মুছে ফেলবেন?", "এটা ফেরানো যাবে না।"],
                     IKM([[IKB("✅ Yes, Delete", callback_data=f"a:d:delete:{uid}"),
                           IKB("❌ Cancel", callback_data=f"a:u:{uid}")]]))
    elif cmd == "add":
        ctx.user_data["await_admin"] = "add"
        await render(q, "➕ ADD USER", ["যে ইউজারকে সীমাহীন অ্যাক্সেস দেবেন তার", "Telegram ID পাঠান 👇",
                                       "(ইউজার /myid দিলে নিজের ID দেখতে পাবে)"], back)
    elif cmd == "find":
        ctx.user_data["await_admin"] = "find"
        await render(q, "🔎 FIND USER", ["ইউজারের Telegram ID পাঠান 👇"], back)
    elif cmd == "bc":
        ctx.user_data["await_admin"] = "bc"
        await render(q, "📢 BROADCAST", ["সবাইকে যে মেসেজ পাঠাতে চান সেটা লিখে পাঠান 👇",
                                        "(ব্লক করা ইউজাররা পাবে না)"], back)
    elif cmd == "bcgo":
        text = ctx.user_data.pop("bc_text", None)
        if not text:
            await render(q, "⚠️ মেসেজ নেই", ["আবার 📢 Broadcast থেকে শুরু করুন।"], back)
            return
        ids = [i for i in all_user_ids() if not is_blocked(i)]
        await render(q, "📢 পাঠানো হচ্ছে...", [f"{len(ids)} জনকে পাঠানো হচ্ছে, অপেক্ষা করুন..."], None)
        ok = fail = 0
        for i in ids:
            try:
                await ctx.bot.send_message(i, box("📢 নোটিস", *[h(x) for x in text.splitlines()]), parse_mode="HTML")
                ok += 1
            except Exception:
                fail += 1
            await asyncio.sleep(0.06)
        await render(q, "✅ ব্রডকাস্ট শেষ", [f"পৌঁছেছে: {ok}", f"পৌঁছায়নি: {fail}"], back)
    elif cmd == "bcno":
        ctx.user_data.pop("bc_text", None)
        await render(q, "❌ বাতিল", ["ব্রডকাস্ট বাতিল করা হয়েছে।"], back)
    elif cmd == "chan":
        st = await channel_status(ctx.bot)
        if st.startswith("✅"):
            try:
                await ctx.bot.send_message(PAY_CHANNEL, box("🧪 TEST", f"🤖 {h(BOT_NAME)}", "চ্যানেল কানেকশন ঠিক আছে ✅"),
                                           parse_mode="HTML")
            except Exception as e:
                st = "❌ " + explain_error(e)
        await render(q, "💳 ইনভয়েস চ্যানেল", [h(st), "", f"চ্যানেল ID: {code(PAY_CHANNEL) if PAY_CHANNEL else 'সেট নেই'}"], back)
    elif cmd == "help":
        await render(q, "ℹ️ HELP", HELP_LINES, back)
    elif cmd == "stop":
        await render(q, "🛑 বট বন্ধ করবেন?", ["বট বন্ধ হলে আবার GitHub Actions থেকে চালাতে হবে।"],
                     IKM([[IKB("✅ Yes, Stop", callback_data="a:stopgo"), IKB("❌ Cancel", callback_data="a:home")]]))
    elif cmd == "stopgo":
        await render(q, "🛑 বট বন্ধ", ["আবার চালাতে GitHub Actions থেকে Run করুন।"], None)
        os._exit(0)


async def admin_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """অ্যাডমিন যখন প্যানেলে ID বা ব্রডকাস্টের লেখা পাঠায়।"""
    u = update.effective_user
    if not u or not update.message:
        return
    if ctx.user_data.get("await_titles"):
        await titles_input(update, ctx)
        return
    if u.id != ADMIN_ID or not update.message.text:
        return
    flag = ctx.user_data.get("await_admin")
    if not flag:
        return
    msg = update.message
    t = msg.text.strip()
    if flag in ("add", "find"):
        try:
            uid = int(t)
        except ValueError:
            await say(msg, "⚠️ ভুল ID", "শুধু সংখ্যা পাঠান (Telegram ID)।")
            raise ApplicationHandlerStop
        ctx.user_data.pop("await_admin", None)
        res = await admin_do(ctx, "add", uid) if flag == "add" else []
        title, lines, kb = user_view(uid)
        await say(msg, title, *res, *([""] if res else []), *lines, kb=kb)
    elif flag.startswith("set:"):
        key = flag.split(":", 1)[1]
        try:
            val = set_setting(key, float(t.replace(",", ".").replace("৳", "").replace("$", "")))
        except ValueError as e:
            await say(msg, "⚠️ ভুল মান", h(str(e)), "আবার সংখ্যা পাঠান।")
            raise ApplicationHandlerStop
        ctx.user_data.pop("await_admin", None)
        try:
            await asyncio.to_thread(git_push, f"settings {key}")
        except Exception:
            pass
        title, lines, kb = prices_view()
        await say(msg, "✅ সেভ হয়েছে", f"নতুন মান: {val}", "", *lines, kb=kb)
    elif flag == "bc":
        ctx.user_data.pop("await_admin", None)
        ctx.user_data["bc_text"] = t
        n = len([i for i in all_user_ids() if not is_blocked(i)])
        await say(msg, "📢 প্রিভিউ", *[h(x) for x in t.splitlines()[:30]], "", f"প্রাপক: {n} জন",
                  kb=IKM([[IKB("✅ Send to All", callback_data="a:bcgo"), IKB("❌ Cancel", callback_data="a:bcno")]]))
    raise ApplicationHandlerStop


_BLOCK_NOTICE = {}
_TASKS = set()


async def _bg_push(msg):
    try:
        await asyncio.to_thread(git_push, msg)
    except Exception:
        pass


async def _refresh_keyboard(update, u):
    """বটের কীবোর্ডের চেহারা বদলালে ইউজারের পুরোনো কীবোর্ড একবার নতুন করে পাঠিয়ে দেয়।"""
    msg = update.message
    chat = getattr(update, "effective_chat", None)
    if not msg or (chat and chat.type != "private") or kb_current(u.id):
        return
    mark_kb(u.id)
    t = asyncio.create_task(_bg_push(f"kb {u.id}"))
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)
    if (msg.text or "").startswith("/start"):            # /start নিজেই কীবোর্ড পাঠায়
        return
    try:
        await msg.reply_text("⌨️ মেনু আপডেট হয়েছে ✨", reply_markup=main_kb(u.id))
    except Exception:
        pass


async def guard(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """প্রতিটা আপডেটে আগে চলে: সদস্য নথিভুক্ত করে, ব্লক করা হলে থামিয়ে দেয়।"""
    u = update.effective_user
    if not u or u.is_bot:
        return
    if touch_member(u):
        t = asyncio.create_task(_bg_push(f"member {u.id}"))
        _TASKS.add(t)
        t.add_done_callback(_TASKS.discard)
    if u.id == ADMIN_ID or not is_blocked(u.id):
        await _refresh_keyboard(update, u)
        return
    if update.callback_query:
        await update.callback_query.answer("⛔ আপনাকে ব্লক করা হয়েছে।", show_alert=True)
    elif update.pre_checkout_query:
        await update.pre_checkout_query.answer(ok=False, error_message="You are blocked.")
    elif update.effective_message:
        t = time.time()
        if t - _BLOCK_NOTICE.get(u.id, 0) > 10:
            _BLOCK_NOTICE[u.id] = t
            await say(update.effective_message, "⛔ আপনাকে ব্লক করা হয়েছে", "আপনি এখন বট ব্যবহার করতে পারবেন না।",
                      f"প্রয়োজনে সাপোর্টে কথা বলুন: {h(ADMIN_USERNAME)}")
    raise ApplicationHandlerStop


# ---- টাইপ করেও চালানোর কমান্ড (একই কাজ, বাটনের বিকল্প) ----
def _target(ctx):
    try:
        return int(ctx.args[0])
    except Exception:
        return None


def _mk(action, usage):
    @admin_only
    async def cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        uid = _target(ctx)
        if not uid:
            await say(update.effective_message, "ℹ️ ব্যবহার", usage)
            return
        await say(update.effective_message, "✅ ফলাফল", *(await admin_do(ctx, action, uid)))
    return cmd


cmd_add = _mk("add", "/adduser 123456789")
cmd_remove = _mk("remove", "/removeuser 123456789")
cmd_suspend = _mk("suspend", "/revoke 123456789")
cmd_restore = _mk("restore", "/restore 123456789")
cmd_block = _mk("block", "/block 123456789")
cmd_unblock = _mk("unblock", "/unblock 123456789")


@admin_only
async def grant_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    try:
        uid, days = int(ctx.args[0]), int(ctx.args[1])
        assert 1 <= days <= 3650
    except Exception:
        await say(update.effective_message, "ℹ️ ব্যবহার", "/grant 123456789 15")
        return
    await say(update.effective_message, "✅ ফলাফল", *(await admin_do(ctx, "grant", uid, days)))


@admin_only
async def prices_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    title, lines, kb = prices_view()
    await say(update.effective_message, title, *lines, kb=kb)


@admin_only
async def setrate_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    try:
        val = set_setting("rate", float(ctx.args[0]))
    except (IndexError, ValueError) as e:
        await say(update.effective_message, "ℹ️ ব্যবহার", "/setrate 130", h(str(e)) if str(e) else "")
        return
    await asyncio.to_thread(git_push, "settings rate")
    await say(update.effective_message, "✅ ডলার রেট বদলেছে", f"১ $ = ৳{val}",
              f"💎 {PLANS[15][0]}: ৳{bdt(15)} · 👑 {PLANS[30][0]}: ৳{bdt(30)}")


@admin_only
async def setprice_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    try:
        days = int(ctx.args[0])
        key = {15: "p15", 30: "p30"}[days]
        val = set_setting(key, float(ctx.args[1]))
    except (IndexError, ValueError, KeyError) as e:
        await say(update.effective_message, "ℹ️ ব্যবহার", "/setprice 15 1.5", "/setprice 30 3", h(str(e)) if str(e) else "")
        return
    await asyncio.to_thread(git_push, f"settings {key}")
    await say(update.effective_message, "✅ দাম বদলেছে", f"{PLANS[days][0]}: ${val} (৳{bdt(days)} · {PLANS[days][2]} ⭐)")


@admin_only
async def users_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    title, lines, kb = users_view()
    await say(update.effective_message, title, *lines, kb=kb)


@admin_only
async def testchannel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    st = await channel_status(ctx.bot)
    if st.startswith("✅"):
        try:
            await ctx.bot.send_message(PAY_CHANNEL, box("🧪 TEST", f"🤖 {h(BOT_NAME)}", "চ্যানেল কানেকশন ঠিক আছে ✅"),
                                       parse_mode="HTML")
        except Exception as e:
            st = "❌ " + explain_error(e)
    await say(update.effective_message, "💳 ইনভয়েস চ্যানেল", h(st), "",
              f"চ্যানেল ID: {code(PAY_CHANNEL) if PAY_CHANNEL else 'সেট নেই'}")


@admin_only
async def stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await say(update.effective_message, "🛑 বট বন্ধ", "আবার চালাতে GitHub Actions থেকে Run করুন।")
    os._exit(0)


async def auto_stop(ctx: ContextTypes.DEFAULT_TYPE):
    await notify(ctx, ADMIN_ID, "⏰ সময় শেষ", "বট বন্ধ হচ্ছে।", "আবার চালাতে Actions থেকে Run করুন।")
    os._exit(0)


async def on_error(update, ctx: ContextTypes.DEFAULT_TYPE):
    err = ctx.error
    await notify(ctx, ADMIN_ID, "⚠️ বটে এরর", h(f"{type(err).__name__}: {str(err)[:300]}"))


async def on_start(app):
    user_cmds = [
        BotCommand("start", "Start & menu"), BotCommand("addlink", "Save a smart link"),
        BotCommand("links", "My smart links"), BotCommand("status", "My plan"),
        BotCommand("premium", "Premium plans"), BotCommand("myid", "My ID"),
        BotCommand("cancel", "Cancel"),
    ]
    try:
        await app.bot.set_my_commands(user_cmds)
        await app.bot.set_my_commands([BotCommand("admin", "Admin panel")] + user_cmds,
                                      scope=BotCommandScopeChat(ADMIN_ID))
    except Exception:
        pass
    global BOT_NAME
    try:
        BOT_NAME = (await app.bot.get_me()).first_name or BOT_NAME
    except Exception:
        pass
    st = await channel_status(app.bot)
    await app.bot.send_message(
        ADMIN_ID, box("✅ বট চালু", f"প্রায় {RUN_MINUTES} মিনিট চলবে।", "",
                      f"💳 ইনভয়েস চ্যানেল: {h(st)}", "", "সব কমান্ড দেখতে /about"),
        parse_mode="HTML")


def main():
    app = ApplicationBuilder().token(TOKEN).post_init(on_start).build()
    app.add_error_handler(on_error)
    app.job_queue.run_once(auto_stop, RUN_MINUTES * 60)

    photo = filters.PHOTO | filters.Document.IMAGE
    text = filters.TEXT & ~filters.COMMAND
    menu = MessageHandler(MENU_FILTER, menu_router)
    cbm = CallbackQueryHandler(cb_menu, pattern=r"^m:")
    app.add_handler(TypeHandler(Update, guard), group=-2)               # ব্লক/নথিভুক্তি আগে
    app.add_handler(MessageHandler(text | filters.Document.ALL, admin_text), group=-1)         # অ্যাডমিনের ID/ব্রডকাস্ট ইনপুট

    # অ্যাডমিন (সব কাজ /admin প্যানেলের বাটনে; টাইপ করেও চলে)
    for name, fn in (("admin", admin_panel), ("about", admin_panel), ("adduser", cmd_add),
                     ("removeuser", cmd_remove), ("users", users_cmd), ("grant", grant_cmd),
                     ("revoke", cmd_suspend), ("restore", cmd_restore), ("block", cmd_block),
                     ("unblock", cmd_unblock), ("testchannel", testchannel), ("stop", stop),
                     ("prices", prices_cmd), ("setrate", setrate_cmd), ("setprice", setprice_cmd)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(admin_cb, pattern=r"^a:"))
    app.add_handler(CallbackQueryHandler(approve_cb, pattern=r"^ap:"))
    app.add_handler(CallbackQueryHandler(reject_cb, pattern=r"^rj:"))

    # সবার জন্য ও পেমেন্ট
    for name, fn in (("myid", myid), ("status", status), ("premium", premium), ("links", links_cmd)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(tb_cb, pattern=r"^tb:"))
    app.add_handler(CallbackQueryHandler(free_cb, pattern=r"^free$"))
    app.add_handler(CallbackQueryHandler(plan_cb, pattern=r"^plan:"))
    app.add_handler(CallbackQueryHandler(star_cb, pattern=r"^star:"))
    app.add_handler(CallbackQueryHandler(pay_cb, pattern=r"^pay:"))
    app.add_handler(CallbackQueryHandler(delete_cb, pattern=r"^del:"))
    app.add_handler(PreCheckoutQueryHandler(precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, paid))

    conv = ConversationHandler(
        entry_points=[
            menu, cbm,
            CommandHandler("start", start),
            CommandHandler("addlink", add_start),
            CommandHandler("bulk", bulk_start),
            MessageHandler(photo, got_photo),
        ],
        states={
            WAIT_PHOTO: [menu, cbm, MessageHandler(photo, got_photo)],
            WAIT_TITLE: [menu, cbm,
                         CallbackQueryHandler(title_pick_cb, pattern=r"^ti:"),
                         CallbackQueryHandler(card_cb, pattern=r"^cd:"),
                         MessageHandler(text, card_text),
                         MessageHandler(photo, got_photo)],
            WAIT_LINK: [menu, cbm,
                        CallbackQueryHandler(pick, pattern=r"^pick:"),
                        MessageHandler(text, got_link),
                        MessageHandler(photo, got_photo)],
            ADD_TITLE: [menu, cbm, MessageHandler(text, add_title)],
            ADD_URL: [menu, cbm, MessageHandler(text, add_url)],
            BULK: [menu, cbm, CallbackQueryHandler(bulk_cb, pattern=r"^bk:"),
                   MessageHandler(photo, bulk_photo), MessageHandler(text, bulk_text)],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            CommandHandler("addlink", add_start),
            CommandHandler("bulk", bulk_start),
            CommandHandler("start", start),
        ],
    )
    app.add_handler(conv)
    app.add_handler(CommandHandler("cancel", cancel))     # কথোপকথনের বাইরেও কাজ করবে
    app.add_handler(MessageHandler(text, proof_text))      # পেমেন্টের TrxID/Order ID লেখা
    app.add_handler(CallbackQueryHandler(stale_btn, pattern=r"^(pick:|skip$|bk:|ti:|cd:)"))
    app.run_polling()


if __name__ == "__main__":
    main()
