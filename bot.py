import os, re, json, html, time, secrets, subprocess, asyncio, urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice,
    ReplyKeyboardMarkup, BotCommand,
)
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler,
    PreCheckoutQueryHandler, ConversationHandler, ContextTypes, filters,
)

TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ALLOWED_USER_ID"])   # অ্যাডমিন = আপনার Telegram ID
OWNER, NAME = os.environ.get("GITHUB_REPOSITORY", "user/repo").split("/")
BASE = os.environ.get("SITE_BASE") or f"https://{OWNER}.github.io/{NAME}"
SHORTEN = os.environ.get("SHORTEN") or "own"   # own = নিজের শর্ট লিংক, ext = is.gd/tinyurl, 0 = বন্ধ
RUN_MINUTES = min(int(os.environ.get("RUN_MINUTES") or 240), 340)

# প্রিমিয়াম প্ল্যান: দিন -> (নাম, ডলার, Telegram Stars সংখ্যা)
STARS_15 = int(os.environ.get("STARS_15D") or 75)    # প্রায় $1
STARS_30 = int(os.environ.get("STARS_30D") or 150)   # প্রায় $2
PLANS = {15: ("১৫ দিন", 1, STARS_15), 30: ("১ মাস", 2, STARS_30)}
DOLLAR_RATE = float(os.environ.get("DOLLAR_RATE") or 127)   # ১ ডলার = ১২৭ টাকা

ADMIN_USERNAME = (os.environ.get("ADMIN_USERNAME") or "@md_sujon_420").strip()   # পেমেন্টের পর যোগাযোগ

# ফ্রি ইউজারদের সীমা
PUBLIC_DAILY = int(os.environ.get("PUBLIC_DAILY") or 1)  # সবার জন্য ফ্রি: দিনে কয়টা লিংক (ট্রায়াল ছাড়াই)
FREE_DAILY = int(os.environ.get("FREE_DAILY") or 5)    # ৭ দিনের ট্রায়ালে দিনে কতটা শেয়ার লিংক
FREE_LINKS = int(os.environ.get("FREE_LINKS") or 1)    # সর্বোচ্চ কতটা লিংক সেভ রাখতে পারবে
FREE_DAYS = int(os.environ.get("FREE_DAYS") or 7)      # ফ্রি ট্রায়াল কত দিনের

# পেমেন্ট তথ্য (GitHub Secrets থেকে আসে, ফাঁকা থাকলে ওই পদ্ধতি দেখাবে না)
BKASH = (os.environ.get("BKASH_NUMBER") or "").strip()
NAGAD = (os.environ.get("NAGAD_NUMBER") or "").strip()
BINANCE_ID = (os.environ.get("BINANCE_PAY_ID") or "").strip()
METHODS = {
    "bkash": ("📱 বিকাশ", BKASH),
    "nagad": ("📱 নগদ", NAGAD),
    "binance": ("🟡 Binance Pay", BINANCE_ID),
}

DOCS = Path("docs")
DATA = Path("data")
for d in (DOCS / "p", DOCS / "img", DOCS / "go", DATA):
    d.mkdir(parents=True, exist_ok=True)
(DOCS / ".nojekyll").touch()
LINKS_FILE = DATA / "links.json"
USERS_FILE = DATA / "users.json"
if not LINKS_FILE.exists():
    LINKS_FILE.write_text("{}", encoding="utf-8")
USAGE_FILE = DATA / "usage.json"
if not USAGE_FILE.exists():
    USAGE_FILE.write_text("{}", encoding="utf-8")
if not USERS_FILE.exists():
    USERS_FILE.write_text('{"users": [], "premium": {}}', encoding="utf-8")

WAIT_PHOTO, WAIT_LINK, ADD_TITLE, ADD_URL = range(4)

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


# ================= ডেটা: ইউজার ও প্রিমিয়াম =================
def now():
    return datetime.now(timezone.utc)


def load_users():
    try:
        d = json.loads(USERS_FILE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    d.setdefault("users", [])
    d.setdefault("premium", {})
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


def has_access(uid):
    return True   # সবাই ব্যবহার করতে পারে, সীমা আলাদাভাবে দেখা হয়


def today():
    return now().strftime("%Y-%m-%d")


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


def daily_limit(uid):
    return FREE_DAILY if trial_running(uid) else PUBLIC_DAILY


def remaining(uid):
    """সীমাহীন হলে None, নইলে আজ বাকি কয়টা।"""
    if is_full(uid):
        return None
    return max(0, daily_limit(uid) - used_today(uid))


def grant_premium(uid, days):
    d = load_users()
    cur = premium_until(uid)
    base = max(now(), cur) if cur else now()
    new = base + timedelta(days=days)
    d["premium"][str(uid)] = new.isoformat(timespec="seconds")
    save_users(d)
    return new


def fmt(dt):
    return dt.strftime("%d %b %Y") + " (UTC)"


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
def git_push(msg):
    def run(*a, check=True):
        return subprocess.run(a, check=check, capture_output=True, text=True)
    run("git", "add", "docs", "data")
    if run("git", "diff", "--cached", "--quiet", check=False).returncode == 0:
        return  # নতুন কিছু নেই
    run("git", "-c", "user.name=bot", "-c", "user.email=bot@users.noreply.github.com",
        "commit", "-m", msg)
    for _ in range(4):
        try:
            run("git", "pull", "--rebase")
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
                api + urllib.parse.quote(url, safe=""),
                headers={"User-Agent": "Mozilla/5.0"})
            out = urllib.request.urlopen(req, timeout=10).read().decode().strip()
            if out.startswith("http"):
                return out
        except Exception:
            continue
    return url


def make_own_short(link):
    """নিজের GitHub Pages-এ ছোট রিডাইরেক্ট পেজ বানায়।"""
    while True:
        code = secrets.token_urlsafe(3).replace("-", "a").replace("_", "b")
        path = DOCS / "go" / f"{code}.html"
        if not path.exists():
            break
    path.write_text(GO_PAGE.format(
        dest=html.escape(link, quote=True),
        dest_js=json.dumps(link).replace("<", "\\u003c")), encoding="utf-8")
    return f"{BASE}/go/{code}.html"


def wait_live(url, tries=36):
    for _ in range(tries):
        try:
            if urllib.request.urlopen(url, timeout=10).status == 200:
                return True
        except Exception:
            pass
        time.sleep(5)
    return False


def pick_keyboard(uid):
    rows = [[InlineKeyboardButton(f"🔗 {l['title'][:40]}", callback_data=f"pick:{i}")]
            for i, l in enumerate(load_links(uid))]
    return InlineKeyboardMarkup(rows) if rows else None


async def ask_link(msg, uid):
    kb = pick_keyboard(uid)
    if kb:
        await msg.reply_text(
            "এবার লিংক বেছে নিন 👇\nঅথবা নতুন লিংক টাইপ করে পাঠান।\n(নতুন লিংক সেভ করতে /addlink)",
            reply_markup=kb)
    else:
        await msg.reply_text("এবার লিংক পাঠান 🔗\n(লিংক সেভ করে রাখতে /addlink)")


def bdt(days):
    return int(round(PLANS[days][1] * DOLLAR_RATE))


ICON = {15: "💎", 30: "👑"}


def plans_text():
    return "💎 প্রিমিয়াম প্ল্যান:\n" + "\n".join(
        f"• {ICON.get(days, '💎')} {n} — ${usd} (৳{bdt(days)})" for days, (n, usd, _) in PLANS.items()
    ) + f"\n\n📩 পেমেন্টের পর যোগাযোগ: {ADMIN_USERNAME}"


def plans_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton(
        f"{ICON.get(days, '💎')} {n} — ${usd} (৳{bdt(days)})", callback_data=f"plan:{days}")]
        for days, (n, usd, _) in PLANS.items()])


def overview_text(uid):
    p15, p30 = PLANS[15], PLANS[30]
    return (
        "👋 স্বাগতম! প্ল্যানগুলো দেখুন 👇\n\n"
        "🆓 ফ্রি (সবার জন্য, নিতে হয় না)\n"
        f"• দিনে {PUBLIC_DAILY}টা লিংক বানানো\n• ছবি আর লিংক দিলেই ফাইনাল রেজাল্ট\n\n"
        f"🎁 {FREE_DAYS} দিনের ট্রায়াল (একবার, বাটন চাপলে চালু)\n"
        f"• দিনে {FREE_DAILY}টা লিংক\n• {FREE_LINKS}টা লিংক সেভ করা\n\n"
        f"💎 {p15[0]} — ${p15[1]} (৳{bdt(15)})\n"
        "• সীমাহীন লিংক বানানো ও সেভ\n• নিজের শিরোনাম\n\n"
        f"👑 {p30[0]} — ${p30[1]} (৳{bdt(30)})\n"
        "• ১৫ দিনের সব সুবিধা, মেয়াদ ৩০ দিন\n\n"
        f"📌 আপনার বর্তমান অবস্থা: {plan_line(uid)}\n"
        f"📩 যোগাযোগ: {ADMIN_USERNAME}")


def full_line(uid):
    if uid == ADMIN_ID:
        return "👑 অ্যাডমিন — সীমাহীন"
    if uid in load_users()["users"]:
        return "✅ অনুমোদিত ইউজার — সীমাহীন"
    return f"💎 প্রিমিয়াম — {fmt(premium_until(uid))} পর্যন্ত"


async def save_trial(uid):
    if ensure_trial(uid):
        try:
            await asyncio.to_thread(git_push, f"trial {uid}")
        except Exception:
            pass


def plans_menu(uid):
    """ট্রায়াল (নেওয়া না হলে) + ১৫ দিন + ১ মাসের বাটন।"""
    rows = []
    if not is_full(uid) and not trial_used(uid):
        rows.append([InlineKeyboardButton(f"🎁 {FREE_DAYS} দিনের ট্রায়াল নিন", callback_data="free")])
    rows += plans_keyboard().inline_keyboard
    return InlineKeyboardMarkup(rows)


async def gate(update: Update):
    """আজকের সীমা শেষ হলে প্ল্যান দেখায়।"""
    uid = update.effective_user.id
    r = remaining(uid)
    if r is None or r > 0:
        return True
    if trial_running(uid):
        text = (f"⏳ আজকের ট্রায়াল সীমা ({FREE_DAILY}টা) শেষ। কাল আবার পাবেন, "
                "অথবা প্রিমিয়াম নিয়ে সীমাহীন ব্যবহার করুন।")
    elif trial_used(uid):
        text = (f"⏳ আজকের ফ্রি লিংক ({PUBLIC_DAILY}টা) শেষ, আর আপনার {FREE_DAYS} দিনের ট্রায়াল শেষ। "
                "আরও ব্যবহার করতে প্রিমিয়াম নিন।")
    else:
        text = f"⏳ আজকের ফ্রি লিংক ({PUBLIC_DAILY}টা) শেষ। আরও ব্যবহার করতে প্ল্যান বেছে নিন 👇"
    await update.effective_message.reply_text(text + "\n\n" + plans_text(), reply_markup=plans_menu(uid))
    return False


def plan_line(uid):
    r = remaining(uid)
    if r is None:
        return "সীমাহীন ✅"
    if trial_running(uid):
        return f"🎁 ট্রায়াল: {days_left(uid)} দিন বাকি, আজ বাকি {r}টা (দিনে {FREE_DAILY}টা)"
    base = f"🆓 ফ্রি: আজ বাকি {r}টা (দিনে {PUBLIC_DAILY}টা)"
    return base + (" — ট্রায়াল শেষ" if trial_used(uid) else "")


# ================= নিচের মেনু বাটন (অ্যাডমিন কমান্ড বাদে) =================
B_NEW = "✨ নতুন লিংক বানান"
B_NEW_L = B_NEW + " 💎"
B_SAVE = "📌 লিংক সেভ করুন"
B_SAVE_L = B_SAVE + " 💎"
B_LINKS = "🔗 আমার লিংক"
B_TITLE = "✏️ নিজের শিরোনাম"
B_TITLE_L = B_TITLE + " 💎"
B_PLAN = "📊 আমার প্ল্যান"
B_PREM = "👑 প্রিমিয়াম প্ল্যান"
B_ID = "🆔 আমার ID"
B_SUP = "💬 সাপোর্ট"
ALL_BUTTONS = [B_NEW, B_NEW_L, B_SAVE, B_SAVE_L, B_LINKS, B_TITLE, B_TITLE_L, B_PLAN, B_PREM, B_ID, B_SUP]
# আগের সংস্করণের পুরোনো বাটন (ইউজারের স্ক্রিনে পুরোনো কীবোর্ড থেকে গেলে যাতে কাজ করে)
LEGACY = {}
for _old, _new in [("🖼️ নতুন লিংক বানান", B_NEW), ("➕ লিংক সেভ করুন", B_SAVE),
                   ("💎 প্রিমিয়াম নিন", B_PREM), ("📩 সাপোর্ট", B_SUP)]:
    for _v in (_old, _old.replace("\ufe0f", "")):
        LEGACY[_v] = _new
        LEGACY[_v + " 💎"] = {B_NEW: B_NEW_L, B_SAVE: B_SAVE_L}.get(_new, _new)
for _t in (B_TITLE, B_TITLE_L):
    LEGACY[_t.replace("\ufe0f", "")] = _t
ALL_MATCH = ALL_BUTTONS + list(LEGACY.keys())
MENU_FILTER = filters.Regex("^(?:" + "|".join(re.escape(b) for b in ALL_MATCH) + ")$")


def menu_kb(uid):
    """ইউজারের অবস্থা অনুযায়ী বাটন সাজায়। সীমা শেষ বা প্রিমিয়াম-ফিচারে 💎 চিহ্ন থাকে।"""
    r = remaining(uid)
    new = B_NEW if (r is None or r > 0) else B_NEW_L
    locked_save = (not is_full(uid)) and (not trial_running(uid) or len(load_links(uid)) >= FREE_LINKS)
    save = B_SAVE_L if locked_save else B_SAVE
    title = B_TITLE if is_full(uid) else B_TITLE_L
    return ReplyKeyboardMarkup(
        [[new], [save, B_LINKS], [title], [B_PLAN, B_PREM], [B_ID, B_SUP]],
        resize_keyboard=True, is_persistent=True,
        input_field_placeholder="ছবি পাঠান বা বাটন চাপুন")


def admin_only(fn):
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if update.effective_user.id != ADMIN_ID:
            await update.effective_message.reply_text("⛔ এটা শুধু অ্যাডমিনের জন্য।")
            return
        return await fn(update, ctx)
    return wrapper


async def notify(ctx, uid, text):
    try:
        await ctx.bot.send_message(uid, text)
    except Exception:
        pass


# ================= সবার জন্য: /start /myid /status /premium =================
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if is_full(uid):
        await update.message.reply_text(
            f"স্বাগতম! আপনার প্ল্যান: {full_line(uid)}\n\nছবি পাঠান 🖼️ বা নিচের মেনু থেকে বেছে নিন 👇\n"
            "(💎 চিহ্ন মানে প্রিমিয়াম লাগবে বা সীমা শেষ)",
            reply_markup=menu_kb(uid))
        return WAIT_PHOTO
    await update.message.reply_text(overview_text(uid), reply_markup=plans_menu(uid))
    await update.message.reply_text(
        "ফ্রিতে এখনই শুরু করতে পারেন, ছবি পাঠান 🖼️ বা নিচের মেনু চাপুন 👇\n(💎 চিহ্ন মানে প্রিমিয়াম লাগবে বা সীমা শেষ)",
        reply_markup=menu_kb(uid))
    return WAIT_PHOTO


async def free_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if is_full(uid):
        await q.message.reply_text(f"আপনার প্ল্যান আগে থেকেই সীমাহীন ✅\n{full_line(uid)}",
                                   reply_markup=menu_kb(uid))
        return
    if trial_running(uid):
        await q.message.reply_text(f"🎁 আপনার ট্রায়াল চলছে।\n{plan_line(uid)}", reply_markup=menu_kb(uid))
        return
    if trial_used(uid):
        await q.message.reply_text(
            f"আপনি আগেই {FREE_DAYS} দিনের ট্রায়াল নিয়েছেন। চালিয়ে যেতে প্রিমিয়াম নিন।\n\n" + plans_text(),
            reply_markup=plans_keyboard())
        return
    await save_trial(uid)
    await q.message.reply_text(
        f"🎁 {FREE_DAYS} দিনের ট্রায়াল চালু!\n{plan_line(uid)}\n\nছবি পাঠান 🖼️ বা নিচের মেনু থেকে বেছে নিন 👇",
        reply_markup=menu_kb(uid))


async def menu_router(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text
    uid = update.effective_user.id
    if t in LEGACY and t not in ALL_BUTTONS:        # পুরোনো কীবোর্ড -> নতুন কীবোর্ড পাঠিয়ে দেওয়া
        t = LEGACY[t]
        await update.message.reply_text("✨ মেনু আপডেট হয়েছে।", reply_markup=menu_kb(uid))
    if t in (B_NEW, B_NEW_L):
        if not await gate(update):
            return ConversationHandler.END
        ctx.user_data.pop("pid", None)
        await update.message.reply_text(
            "ছবি পাঠান 🖼️\n(ছবির ক্যাপশনে নিজের শিরোনাম লেখা শুধু প্রিমিয়ামে 💎)",
            reply_markup=menu_kb(uid))
        return WAIT_PHOTO
    if t in (B_SAVE, B_SAVE_L):
        return await add_start(update, ctx)
    if t == B_LINKS:
        await links_cmd(update, ctx)
        return
    if t in (B_TITLE, B_TITLE_L):
        if is_full(uid):
            await update.message.reply_text("✏️ ছবি পাঠানোর সময় ক্যাপশনে শিরোনাম লিখুন, কার্ডে সেটাই দেখাবে।")
        else:
            await update.message.reply_text(
                "💎 নিজের শিরোনাম শুধু প্রিমিয়াম ইউজারদের জন্য। ফ্রিতে কার্ডে \"Watch Now\" বসে।\n\n"
                + plans_text(), reply_markup=plans_keyboard())
        return
    if t == B_PLAN:
        await status(update, ctx)
    elif t == B_PREM:
        await premium(update, ctx)
    elif t == B_ID:
        await myid(update, ctx)
    elif t == B_SUP:
        await update.message.reply_text(f"📩 সাপোর্ট ও পেমেন্টের পর যোগাযোগ: {ADMIN_USERNAME}")


async def myid(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"🆔 আপনার Telegram ID: {update.effective_user.id}")


async def status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if is_full(uid):
        await update.message.reply_text(f"আপনার প্ল্যান: {full_line(uid)}")
    else:
        await update.message.reply_text(
            f"{plan_line(uid)}\n\nআরও সুবিধা চাইলে 👇\n\n" + plans_text(), reply_markup=plans_menu(uid))


async def premium(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(plans_text() + "\n\nপ্ল্যান বেছে নিন 👇",
                                    reply_markup=plans_keyboard())


# ================= পেমেন্ট =================
async def plan_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    days = int(q.data.split(":")[1])
    name, usd, stars = PLANS[days]
    rows = [[InlineKeyboardButton(f"⭐ Telegram Stars ({stars} ⭐) — অটো", callback_data=f"star:{days}")]]
    for key, (label, value) in METHODS.items():
        if value:
            rows.append([InlineKeyboardButton(label, callback_data=f"pay:{key}:{days}")])
    await q.message.reply_text(
        f"{name} — ${usd} (৳{bdt(days)})\nপেমেন্টের পদ্ধতি বেছে নিন 👇",
        reply_markup=InlineKeyboardMarkup(rows))


async def star_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    days = int(q.data.split(":")[1])
    name, usd, stars = PLANS[days]
    await ctx.bot.send_invoice(
        chat_id=q.message.chat_id,
        title=f"প্রিমিয়াম {name}",
        description=f"{name}-এর প্রিমিয়াম অ্যাক্সেস (${usd})",
        payload=f"prem:{days}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(f"প্রিমিয়াম {name}", stars)],
    )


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
    await update.message.reply_text(
        f"🎉 পেমেন্ট সফল! প্রিমিয়াম চালু, মেয়াদ {fmt(new)} পর্যন্ত।\nএখন ছবি পাঠিয়ে শুরু করুন 🖼️")
    await notify(ctx, ADMIN_ID,
                 f"💰 নতুন পেমেন্ট (Stars)\nইউজার: {uid}\nপ্ল্যান: {days} দিন, {p.total_amount} ⭐\n"
                 f"চার্জ ID: {p.telegram_payment_charge_id}")


def pay_instructions(method, days):
    name, usd, _ = PLANS[days]
    if method == "binance":
        body = (f"🟡 Binance Pay — {name}\n\nPay ID: {BINANCE_ID}\nপরিমাণ: {usd} USDT (${usd})\n\n"
                "Binance অ্যাপে Pay → Send → Pay ID দিয়ে উপরের পরিমাণ পাঠান।\n\n"
                "পাঠানোর পর Order ID অথবা স্ক্রিনশট এখানে পাঠান।")
    else:
        label, number = METHODS[method]
        body = (f"{label} পেমেন্ট — {name}\n\nনম্বর: {number}\nপরিমাণ: ৳{bdt(days)}\n\n"
                "টাকা পাঠিয়ে TrxID অথবা স্ক্রিনশট এখানে পাঠান।")
    return body + ("\n\n✅ অ্যাডমিন যাচাই করে অনুমোদন দিলেই প্রিমিয়াম নিজে থেকে চালু হয়ে যাবে।"
                   f"\nপেমেন্টের পর অ্যাডমিনকে মেসেজ দিন: {ADMIN_USERNAME}\n(বাতিল করতে /cancel)")


async def pay_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    _, method, days = q.data.split(":")
    days = int(days)
    if method not in METHODS or not METHODS[method][1]:
        await q.message.reply_text(f"এই পদ্ধতি এখনো চালু হয়নি। অ্যাডমিনকে মেসেজ দিন: {ADMIN_USERNAME}\nপেমেন্ট করার পর তিনি অ্যাড করে দেবেন।")
        return
    ctx.user_data["await_proof"] = {"days": days, "method": method}
    await q.message.reply_text(pay_instructions(method, days))


async def send_proof(update: Update, ctx: ContextTypes.DEFAULT_TYPE, info):
    m = update.message
    u = update.effective_user
    days, method = info["days"], info["method"]
    name, usd, _ = PLANS[days]
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ অনুমোদন", callback_data=f"ap:{u.id}:{days}"),
        InlineKeyboardButton("❌ বাতিল", callback_data=f"rj:{u.id}"),
    ]])
    cap = (f"💳 পেমেন্ট প্রুফ\nইউজার: {u.full_name} (ID {u.id})\n"
           f"প্ল্যান: {name} — ${usd} (৳{bdt(days)})\nপদ্ধতি: {METHODS[method][0]}")
    if m.photo:
        await ctx.bot.send_photo(ADMIN_ID, m.photo[-1].file_id, caption=cap, reply_markup=kb)
    elif m.document:
        await ctx.bot.send_document(ADMIN_ID, m.document.file_id, caption=cap, reply_markup=kb)
    else:
        await ctx.bot.send_message(ADMIN_ID, cap + f"\nTrxID/Order ID: {m.text.strip()[:200]}", reply_markup=kb)
    await m.reply_text(f"✅ পেমেন্টের তথ্য অ্যাডমিনের কাছে পাঠানো হয়েছে। অনুমোদন হলেই চালু হবে, আমি জানিয়ে দেব।\nদেরি হলে অ্যাডমিনকে মেসেজ দিন: {ADMIN_USERNAME}")


async def proof_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    info = ctx.user_data.pop("await_proof", None)
    if info:
        await send_proof(update, ctx, info)


async def approve_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id != ADMIN_ID:
        return
    _, uid, days = q.data.split(":")
    new = grant_premium(int(uid), int(days))
    try:
        await asyncio.to_thread(git_push, f"premium {uid}")
    except Exception:
        pass
    await q.edit_message_reply_markup(reply_markup=None)
    await q.message.reply_text(f"✅ অনুমোদিত: {uid}, {days} দিন, মেয়াদ {fmt(new)}")
    await notify(ctx, int(uid), f"🎉 প্রিমিয়াম চালু হয়েছে! মেয়াদ {fmt(new)} পর্যন্ত।\nছবি পাঠিয়ে শুরু করুন 🖼️")


async def reject_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id != ADMIN_ID:
        return
    uid = int(q.data.split(":")[1])
    await q.edit_message_reply_markup(reply_markup=None)
    await q.message.reply_text(f"❌ বাতিল করা হয়েছে: {uid}")
    await notify(ctx, uid, "❌ আপনার পেমেন্ট যাচাই করা যায়নি। অ্যাডমিনের সাথে যোগাযোগ করুন।")


# ================= অ্যাডমিন কমান্ড =================
ABOUT = """🛠️ কমান্ড তালিকা (শুধু অ্যাডমিন দেখতে পারে)

👑 অ্যাডমিন:
/about - এই তালিকা
/adduser ID - ইউজার যোগ (সীমাহীন অ্যাক্সেস)
/removeuser ID - ইউজার সরানো (সব অ্যাক্সেস বন্ধ)
/users - সব ইউজার ও প্রিমিয়ামের মেয়াদ
/grant ID দিন - হাতে প্রিমিয়াম দেওয়া (যেমন /grant 123456 15)
/revoke ID - প্রিমিয়াম বাতিল
/stop - বট বন্ধ করা

👤 সবার জন্য (নিচে বাটন আকারেও থাকে, সীমা শেষ বা প্রিমিয়াম ফিচারে 💎 চিহ্ন):
/start - শুরু ও মেনু
/myid - নিজের Telegram ID দেখা
/status - নিজের প্ল্যান দেখা
/premium - প্রিমিয়াম প্ল্যান ও পেমেন্ট

✅ সবাই (ফ্রিতে সীমিত, প্রিমিয়াম বা যোগ করা ইউজারের সীমাহীন):
ছবি পাঠানো - ছবির লিংক বানানো শুরু
/addlink - টাইটেলসহ লিংক সেভ করা
/links - সেভ করা লিংক দেখা ও মোছা
/cancel - চলমান কাজ বাতিল

🆓 ফ্রি (সবার জন্য): দিনে ১টা লিংক, ট্রায়াল ছাড়াই (PUBLIC_DAILY)
🎁 ৭ দিনের ট্রায়াল (বাটন চাপলে, একবার): দিনে ৫টা, ১টা সেভ (FREE_DAYS / FREE_DAILY / FREE_LINKS)
💎 প্ল্যান: ১৫ দিন $1 (৳127), ১ মাস $2 (৳254)
পেমেন্ট: Telegram Stars (অটো), বিকাশ, নগদ, Binance Pay।
বিকাশ/নগদ/Binance Pay-এ ইউজার TrxID/Order ID বা স্ক্রিনশট পাঠালে আপনার কাছে ✅/❌ বাটন আসে। ✅ চাপলেই প্রিমিয়াম অটো চালু হয়।"""


@admin_only
async def about(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(ABOUT)


def _target(ctx):
    try:
        return int(ctx.args[0])
    except Exception:
        return None


@admin_only
async def adduser(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = _target(ctx)
    if not uid:
        await update.message.reply_text("ব্যবহার: /adduser 123456789")
        return
    d = load_users()
    if uid in d["users"]:
        await update.message.reply_text("এই ইউজার আগেই যোগ করা আছে।")
        return
    d["users"].append(uid)
    save_users(d)
    await asyncio.to_thread(git_push, f"add user {uid}")
    await update.message.reply_text(f"✅ ইউজার যোগ হয়েছে: {uid}")
    await notify(ctx, uid, "✅ আপনাকে বট ব্যবহারের অনুমতি দেওয়া হয়েছে। /start চাপুন।")


@admin_only
async def removeuser(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = _target(ctx)
    if not uid:
        await update.message.reply_text("ব্যবহার: /removeuser 123456789")
        return
    d = load_users()
    found = uid in d["users"] or str(uid) in d["premium"]
    d["users"] = [x for x in d["users"] if x != uid]
    d["premium"].pop(str(uid), None)
    save_users(d)
    await asyncio.to_thread(git_push, f"remove user {uid}")
    await update.message.reply_text(
        f"🗑️ ইউজার সরানো হয়েছে: {uid}" if found else "এই ID তালিকায় ছিল না।")
    if found:
        await notify(ctx, uid, "⛔ আপনার বট অ্যাক্সেস বন্ধ করা হয়েছে।")


@admin_only
async def users_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    d = load_users()
    lines = [f"✅ {u} — সীমাহীন ইউজার" for u in d["users"]]
    for u, exp in d["premium"].items():
        try:
            dt = datetime.fromisoformat(exp)
            state = f"মেয়াদ {fmt(dt)}" + ("" if dt > now() else " (শেষ)")
        except Exception:
            state = "?"
        lines.append(f"💎 {u} — প্রিমিয়াম, {state}")
    await update.message.reply_text("\n".join(lines) if lines else "কোনো ইউজার নেই। /adduser দিয়ে যোগ করুন।")


@admin_only
async def grant_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    try:
        uid, days = int(ctx.args[0]), int(ctx.args[1])
        assert 1 <= days <= 3650
    except Exception:
        await update.message.reply_text("ব্যবহার: /grant 123456789 15")
        return
    new = grant_premium(uid, days)
    await asyncio.to_thread(git_push, f"grant {uid}")
    await update.message.reply_text(f"💎 প্রিমিয়াম দেওয়া হয়েছে: {uid}, মেয়াদ {fmt(new)}")
    await notify(ctx, uid, f"💎 আপনার প্রিমিয়াম চালু হয়েছে, মেয়াদ {fmt(new)} পর্যন্ত। /start চাপুন।")


@admin_only
async def revoke_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = _target(ctx)
    if not uid:
        await update.message.reply_text("ব্যবহার: /revoke 123456789")
        return
    d = load_users()
    had = d["premium"].pop(str(uid), None)
    save_users(d)
    await asyncio.to_thread(git_push, f"revoke {uid}")
    await update.message.reply_text("প্রিমিয়াম বাতিল হয়েছে।" if had else "এই ID-র প্রিমিয়াম ছিল না।")


@admin_only
async def stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🛑 বট বন্ধ হচ্ছে। আবার চালাতে GitHub Actions থেকে Run করুন।")
    os._exit(0)


async def auto_stop(ctx: ContextTypes.DEFAULT_TYPE):
    await notify(ctx, ADMIN_ID, "⏰ সময় শেষ, বট বন্ধ হচ্ছে। আবার চালাতে Actions থেকে Run করুন।")
    os._exit(0)


async def on_error(update, ctx: ContextTypes.DEFAULT_TYPE):
    err = ctx.error
    try:
        await ctx.bot.send_message(ADMIN_ID, f"⚠️ বটে এরর: {type(err).__name__}: {str(err)[:300]}")
    except Exception:
        pass


async def on_start(app):
    try:
        await app.bot.set_my_commands([
            BotCommand("start", "শুরু ও মেনু"),
            BotCommand("addlink", "লিংক সেভ করুন"),
            BotCommand("links", "সেভ করা লিংক"),
            BotCommand("status", "আমার প্ল্যান"),
            BotCommand("premium", "প্রিমিয়াম নিন"),
            BotCommand("myid", "আমার ID"),
            BotCommand("cancel", "বাতিল"),
        ])
    except Exception:
        pass
    await app.bot.send_message(
        ADMIN_ID, f"✅ বট চালু হয়েছে, প্রায় {RUN_MINUTES} মিনিট চলবে।\nসব কমান্ড দেখতে /about")


# ================= ছবি -> ছবির লিংক =================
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
        await m.reply_text("এটা ছবি নয়, ছবি পাঠান")
        return WAIT_PHOTO

    await m.reply_text("⏳ ছবিটা লিংকে রূপান্তর করছি...")
    pid = secrets.token_urlsafe(6).replace("-", "a").replace("_", "b")
    try:
        f = await ctx.bot.get_file(file_id)
        await f.download_to_drive(DOCS / "img" / f"{pid}.jpg")
        await asyncio.to_thread(git_push, f"image {pid}")
    except Exception as e:
        await m.reply_text(f"⚠️ ছবি সেভ করা যায়নি: {e}\nআবার ছবি পাঠান।")
        return WAIT_PHOTO

    ctx.user_data["pid"] = pid
    ctx.user_data["caption"] = (m.caption or "").strip()
    await m.reply_text(f"🖼️ ছবির লিংক:\n{BASE}/img/{pid}.jpg", disable_web_page_preview=True)
    await ask_link(m, uid)
    return WAIT_LINK


# ================= লিংক নেওয়া, শর্ট করা, জোড়া লাগানো =================
async def got_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    link = (m.text or "").strip()
    if not link.startswith(("http://", "https://")):
        await m.reply_text("লিংক https:// দিয়ে শুরু হতে হবে, আবার পাঠান বা নিচের বাটন চাপুন")
        return WAIT_LINK
    return await finish(m, ctx, link)


async def pick(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not has_access(q.from_user.id):
        return WAIT_LINK
    links = load_links(q.from_user.id)
    i = int(q.data.split(":")[1])
    if i >= len(links):
        await q.message.reply_text("লিংকটা পাওয়া যায়নি, /links দিয়ে দেখুন")
        return WAIT_LINK
    await q.message.reply_text(f"✅ বেছেছেন: {links[i]['title']}")
    return await finish(q.message, ctx, links[i]["url"])


async def stale_pick(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    await q.message.reply_text("এই বাটনটা পুরোনো হয়ে গেছে। আবার ছবি পাঠান 🖼️")


async def finish(msg, ctx, link):
    pid = ctx.user_data.get("pid")
    if not pid:
        await msg.reply_text("আগে ছবি পাঠান 🖼️")
        return WAIT_PHOTO

    if SHORTEN == "own":
        link = make_own_short(link)
        await msg.reply_text(f"✂️ আপনার নিজের শর্ট লিংক:\n{link}", disable_web_page_preview=True)
    elif SHORTEN == "ext":
        short = await asyncio.to_thread(shorten, link)
        if short != link:
            await msg.reply_text(f"✂️ শর্ট লিংক:\n{short}", disable_web_page_preview=True)
        link = short

    await msg.reply_text("🧩 ছবির লিংক আর শর্ট লিংক জোড়া লাগাচ্ছি...")
    uid = ctx.user_data.get("uid", 0)
    lines = ctx.user_data.get("caption", "").splitlines()
    had_caption = bool(lines)
    if not is_full(uid):
        lines = []                       # নিজের শিরোনাম শুধু প্রিমিয়ামে 💎
    title = html.escape(lines[0]) if lines else "Watch Now"   # ক্যাপশন না দিলে "Watch Now"
    if len(lines) > 1:
        dsc = html.escape(" ".join(lines[1:]))
        desc_meta = (f'<meta property="og:description" content="{dsc}">\n'
                     f'<meta name="twitter:description" content="{dsc}">')
    else:
        desc_meta = ""
    url = f"{BASE}/p/{pid}.html"
    page = PAGE.format(
        title=title, desc_meta=desc_meta, page_url=url,
        image=f"{BASE}/img/{pid}.jpg",
        dest=html.escape(link, quote=True),
        dest_js=json.dumps(link).replace("<", "\\u003c"),
    )
    (DOCS / "p" / f"{pid}.html").write_text(page, encoding="utf-8")
    uid = ctx.user_data.get("uid", 0)
    if not is_full(uid):
        add_usage(uid, 1)
    try:
        await asyncio.to_thread(git_push, f"page {pid}")
    except Exception as e:
        if not is_full(uid):
            add_usage(uid, -1)
        await msg.reply_text(f"⚠️ লিংক বানানো যায়নি: {e}")
        return WAIT_PHOTO

    await msg.reply_text(f"✅ আপনার শেয়ার লিংক:\n{url}", disable_web_page_preview=True)
    ctx.user_data.pop("pid", None)
    await msg.reply_text("এটা যেখানে খুশি পেস্ট করুন। লাইভ হতে ১-২ মিনিট লাগতে পারে, হলে জানাবো।",
                         reply_markup=menu_kb(uid))
    if had_caption and not is_full(uid):
        await msg.reply_text("ℹ️ নিজের শিরোনাম 💎 শুধু প্রিমিয়ামে। ফ্রিতে কার্ডে \"Watch Now\" বসেছে।")
    r = remaining(uid)
    if r is not None:
        if r > 0:
            await msg.reply_text(f"🆓 আজ আর {r}টা লিংক বাকি।")
        else:
            await msg.reply_text("⏳ আজকের ফ্রি লিংক শেষ। আরও বানাতে প্ল্যান বেছে নিন 👇\n\n" + plans_text(),
                                 reply_markup=plans_menu(uid))

    if await asyncio.to_thread(wait_live, url):
        await msg.reply_text("🟢 লিংক লাইভ হয়েছে। আরেকটা করতে ছবি পাঠান।")
    else:
        await msg.reply_text("⚠️ এখনো লাইভ হয়নি। একটু পরে আবার চেষ্টা করুন।")
    return WAIT_PHOTO


# ================= লিংক সেভ করা (/addlink) ও মোছা (/links) =================
async def add_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_full(uid) and not trial_running(uid):
        if trial_used(uid):
            text = f"⏳ আপনার {FREE_DAYS} দিনের ট্রায়াল শেষ। লিংক সেভ করতে প্রিমিয়াম নিন 💎"
        else:
            text = f"🔒 লিংক সেভ করা {FREE_DAYS} দিনের ট্রায়াল বা প্রিমিয়ামে পাওয়া যায় 💎"
        await update.message.reply_text(text + "\n\n" + plans_text(), reply_markup=plans_menu(uid))
        return ConversationHandler.END
    if not is_full(uid) and len(load_links(uid)) >= FREE_LINKS:
        await update.message.reply_text(
            f"🔒 ট্রায়ালে সর্বোচ্চ {FREE_LINKS}টা লিংক সেভ করা যায়। /links দিয়ে পুরোনোটা মুছুন "
            "অথবা প্রিমিয়াম নিয়ে সীমাহীন সেভ করুন।\n\n" + plans_text(),
            reply_markup=plans_keyboard())
        return ConversationHandler.END
    await update.message.reply_text("লিংকের টাইটেল লিখুন (যেমন: Avatar মুভি) ✏️")
    return ADD_TITLE


async def add_title(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data["new_title"] = update.message.text.strip()[:60]
    await update.message.reply_text("এবার লিংকটা পাঠান 🔗")
    return ADD_URL


async def add_url(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    uid = update.effective_user.id
    link = (m.text or "").strip()
    if not link.startswith(("http://", "https://")):
        await m.reply_text("লিংক https:// দিয়ে শুরু হতে হবে, আবার পাঠান")
        return ADD_URL
    links = load_links(uid)
    links.append({"title": ctx.user_data.pop("new_title", "লিংক"), "url": link})
    save_links(uid, links)
    try:
        await asyncio.to_thread(git_push, "save link")
    except Exception as e:
        await m.reply_text(f"⚠️ লিংক সেভ হয়নি: {e}")
        return WAIT_PHOTO
    await m.reply_text(f"✅ সেভ হয়েছে। এখন মোট {len(links)}টা লিংক আছে।")
    if ctx.user_data.get("pid"):
        await ask_link(m, uid)
        return WAIT_LINK
    await m.reply_text("ছবি পাঠান 🖼️")
    return WAIT_PHOTO


async def links_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    links = load_links(update.effective_user.id)
    if not links:
        await update.message.reply_text("কোনো লিংক সেভ নেই। /addlink দিয়ে যোগ করুন।")
        return
    text = "\n\n".join(f"{i+1}. {l['title']}\n{l['url']}" for i, l in enumerate(links))
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(
        f"❌ {i+1}. {l['title'][:30]}", callback_data=f"del:{i}")] for i, l in enumerate(links)])
    await update.message.reply_text(text, reply_markup=kb, disable_web_page_preview=True)


async def delete_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if not has_access(uid):
        return
    links = load_links(uid)
    i = int(q.data.split(":")[1])
    if i >= len(links):
        await q.message.reply_text("লিংকটা আগেই মোছা হয়েছে। /links দিয়ে আবার দেখুন।")
        return
    gone = links.pop(i)
    save_links(uid, links)
    try:
        await asyncio.to_thread(git_push, "delete link")
    except Exception as e:
        await q.message.reply_text(f"⚠️ মোছা যায়নি: {e}")
        return
    await q.message.reply_text(f"🗑️ মুছে ফেলা হয়েছে: {gone['title']}\nতালিকা দেখতে /links")


async def cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    await update.message.reply_text("বাতিল। নতুন করতে ছবি পাঠান।")
    return WAIT_PHOTO if has_access(update.effective_user.id) else ConversationHandler.END


def main():
    app = ApplicationBuilder().token(TOKEN).post_init(on_start).build()
    app.add_error_handler(on_error)
    app.job_queue.run_once(auto_stop, RUN_MINUTES * 60)

    photo = filters.PHOTO | filters.Document.IMAGE
    text = filters.TEXT & ~filters.COMMAND

    # অ্যাডমিন
    app.add_handler(CommandHandler("about", about))
    app.add_handler(CommandHandler("adduser", adduser))
    app.add_handler(CommandHandler("removeuser", removeuser))
    app.add_handler(CommandHandler("users", users_cmd))
    app.add_handler(CommandHandler("grant", grant_cmd))
    app.add_handler(CommandHandler("revoke", revoke_cmd))
    app.add_handler(CommandHandler("stop", stop))
    app.add_handler(CallbackQueryHandler(approve_cb, pattern=r"^ap:"))
    app.add_handler(CallbackQueryHandler(reject_cb, pattern=r"^rj:"))

    # সবার জন্য ও পেমেন্ট
    app.add_handler(CommandHandler("myid", myid))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("premium", premium))
    app.add_handler(CommandHandler("links", links_cmd))
    app.add_handler(CallbackQueryHandler(free_cb, pattern=r"^free$"))
    app.add_handler(CallbackQueryHandler(plan_cb, pattern=r"^plan:"))
    app.add_handler(CallbackQueryHandler(star_cb, pattern=r"^star:"))
    app.add_handler(CallbackQueryHandler(pay_cb, pattern=r"^pay:"))
    app.add_handler(CallbackQueryHandler(delete_cb, pattern=r"^del:"))
    app.add_handler(PreCheckoutQueryHandler(precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, paid))

    conv = ConversationHandler(
        entry_points=[
            MessageHandler(MENU_FILTER, menu_router),
            CommandHandler("start", start),
            CommandHandler("addlink", add_start),
            MessageHandler(photo, got_photo),
        ],
        states={
            WAIT_PHOTO: [MessageHandler(MENU_FILTER, menu_router), MessageHandler(photo, got_photo)],
            WAIT_LINK: [
                MessageHandler(MENU_FILTER, menu_router),
                CallbackQueryHandler(pick, pattern=r"^pick:"),
                MessageHandler(text, got_link),
                MessageHandler(photo, got_photo),
            ],
            ADD_TITLE: [MessageHandler(MENU_FILTER, menu_router), MessageHandler(text, add_title)],
            ADD_URL: [MessageHandler(MENU_FILTER, menu_router), MessageHandler(text, add_url)],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            CommandHandler("addlink", add_start),
            CommandHandler("start", start),
        ],
    )
    app.add_handler(conv)
    app.add_handler(CommandHandler("cancel", cancel))   # কথোপকথনের বাইরেও কাজ করবে
    app.add_handler(MessageHandler(text, proof_text))     # পেমেন্টের TrxID/TXID লেখা
    app.add_handler(CallbackQueryHandler(stale_pick, pattern=r"^pick:"))
    app.run_polling()


if __name__ == "__main__":
    main()
