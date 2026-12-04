import os, re, json, html, time, secrets, subprocess, asyncio, urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from telegram import (
    Update, InlineKeyboardButton as IKB, InlineKeyboardMarkup as IKM, LabeledPrice,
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
for f_, init in ((LINKS_FILE, "{}"), (USAGE_FILE, "{}"), (INVOICES_FILE, '{"done": {}}'), (USERS_FILE, '{"users": [], "premium": {}}')):
    if not f_.exists():
        f_.write_text(init, encoding="utf-8")

WAIT_PHOTO, WAIT_TITLE, WAIT_LINK, ADD_TITLE, ADD_URL = range(5)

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


async def say(msg, title, *lines, kb=None):
    return await msg.reply_text(box(title, *lines), parse_mode="HTML", reply_markup=kb,
                                disable_web_page_preview=True)


async def notify(ctx, uid, title, *lines):
    try:
        await ctx.bot.send_message(uid, box(title, *lines), parse_mode="HTML")
    except Exception:
        pass


class Progress:
    """লোডিং বার: একটা মেসেজ বারবার এডিট হয়ে ধাপ দেখায়, শেষে ফলাফলে বদলে যায়।"""
    BAR = ["▱▱▱▱▱", "▰▱▱▱▱", "▰▰▱▱▱", "▰▰▰▱▱", "▰▰▰▰▱", "▰▰▰▰▰"]

    def __init__(self, msg, title):
        self.msg, self.title, self.m = msg, title, None

    async def start(self, n, text):
        self.m = await say(self.msg, self.title, f"{self.BAR[n]} {n * 20}%", text)

    async def update(self, n, text):
        try:
            await self.m.edit_text(box(self.title, f"{self.BAR[n]} {n * 20}%", text), parse_mode="HTML")
        except Exception:
            pass

    async def finish(self, title, *lines, kb=None):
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
    save_users(d)
    return new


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
    return int(round(PLANS[days][1] * DOLLAR_RATE))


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
ACTION_BY_LABEL = {B_NEW: "new", B_NEW_L: "new", B_PLAN: "plan", B_PREM: "prem", B_MORE: "more"}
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
    return ReplyKeyboardMarkup([[new], [B_PLAN, B_PREM], [B_MORE]], resize_keyboard=True,
                               is_persistent=True, input_field_placeholder="Send a photo or tap a button")


def more_keyboard(uid):
    full = is_full(uid)
    save_locked = (not full) and (not trial_running(uid) or len(load_links(uid)) >= FREE_LINKS)
    return IKM([
        [IKB("📌 Save Link" + (" 💎" if save_locked else ""), callback_data="m:save"),
         IKB("🔗 My Links", callback_data="m:links")],
        [IKB("✏️ Custom Title" + ("" if full else " 💎"), callback_data="m:title")],
        [IKB("🆔 My ID", callback_data="m:id"), IKB("💬 Support", callback_data="m:sup")],
    ])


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
    await say(update.effective_message, "👑 প্রিমিয়াম প্ল্যান", *plans_lines(), "", "প্ল্যান বেছে নিন 👇",
              kb=plans_menu(uid))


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
        note = ("ক্যাপশনে শিরোনাম লিখলে কার্ডে দেখাবে" if is_full(uid)
                else "💎 নিজের শিরোনাম শুধু প্রিমিয়ামে")
        await say(msg, "✨ নতুন লিংক", "ছবি পাঠান 🖼️", "", note)
        return WAIT_PHOTO
    if action == "save":
        return await add_start(update, ctx)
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


async def cb_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    return await run_action(q.data.split(":", 1)[1], update, ctx)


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
    prog = Progress(m, "⏳ ছবি প্রসেস হচ্ছে")
    await prog.start(1, "ছবি নামানো হচ্ছে...")
    pid = secrets.token_urlsafe(6).replace("-", "a").replace("_", "b")
    try:
        f = await ctx.bot.get_file(file_id)
        await f.download_to_drive(DOCS / "img" / f"{pid}.jpg")
        await prog.update(3, "☁️ ছবির লিংক বানানো হচ্ছে...")
        await asyncio.to_thread(git_push, f"image {pid}")
    except Exception as e:
        await prog.finish("⚠️ ছবি সেভ হয়নি", h(str(e)[:200]), "আবার ছবি পাঠান।")
        return WAIT_PHOTO

    ctx.user_data["pid"] = pid
    ctx.user_data["title"] = None
    cap = (m.caption or "").strip()
    await prog.finish("🖼️ ছবির লিংক রেডি", code(f"{BASE}/img/{pid}.jpg"), "(ট্যাপ করলে কপি হবে)")

    if is_full(uid):
        if cap:                                  # ক্যাপশন থাকলে সেটাই শিরোনাম
            ctx.user_data["title"] = cap
            await ask_link(m, uid)
            return WAIT_LINK
        await say(m, "✏️ নিজের শিরোনাম", "কার্ডে যে লেখা দেখাতে চান সেটা পাঠান।",
                  "না চাইলে Skip চাপুন 👇", kb=IKM([[IKB("⏭ Skip", callback_data="skip")]]))
        return WAIT_TITLE
    if cap:
        await say(m, "💎 শিরোনাম লক", "নিজের শিরোনাম শুধু প্রিমিয়ামে।", "ফ্রিতে কার্ডে \"Watch Now\" বসবে।")
    await ask_link(m, uid)
    return WAIT_LINK


# ================= ধাপ ২: শিরোনাম (প্রিমিয়াম, Skip করা যায়) =================
async def got_title(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    ctx.user_data["title"] = (m.text or "").strip()[:300]
    await say(m, "✅ শিরোনাম সেভ", h(ctx.user_data["title"].splitlines()[0][:100] if ctx.user_data["title"] else ""))
    await ask_link(m, update.effective_user.id)
    return WAIT_LINK


async def skip_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    ctx.user_data["title"] = None
    await ask_link(q.message, q.from_user.id)
    return WAIT_LINK


# ================= ধাপ ৩: লিংক নেওয়া =================
async def ask_link(msg, uid):
    links = load_links(uid)
    kb = None
    if links:
        kb = IKM([[IKB(f"🔗 {l['title'][:40]}", callback_data=f"pick:{i}")] for i, l in enumerate(links)])
        await say(msg, "🔗 লিংক বেছে নিন", "নিচের সেভ করা লিংক থেকে বেছে নিন 👇",
                  "অথবা নতুন লিংক টাইপ করে পাঠান।", kb=kb)
    else:
        await say(msg, "🔗 লিংক পাঠান", "মুভি সাইটের লিংক পাঠান।", "", "(লিংক সেভ করতে ☰ More → Save Link)")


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
    await q.answer()
    await say(q.message, "⌛ বাটন পুরোনো", "এই বাটনটা আর কাজ করছে না।", "নতুন করে ছবি পাঠান 🖼️")


# ================= ধাপ ৪: শর্ট করা, জোড়া লাগানো, ফাইনাল লিংক =================
async def finish(msg, ctx, link):
    pid = ctx.user_data.get("pid")
    if not pid:
        await say(msg, "⚠️ আগে ছবি দিন", "আগে ছবি পাঠান 🖼️")
        return WAIT_PHOTO
    uid = ctx.user_data.get("uid", 0)

    await chat_action(ctx, msg, "typing")
    prog = Progress(msg, "⚙️ ফাইনাল লিংক বানানো হচ্ছে")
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
    title_text = ctx.user_data.get("title") if is_full(uid) else None
    lines = (title_text or "").splitlines()
    title = html.escape(lines[0]) if lines else "Watch Now"
    if len(lines) > 1:
        dsc = html.escape(" ".join(lines[1:]))
        desc_meta = (f'<meta property="og:description" content="{dsc}">\n'
                     f'<meta name="twitter:description" content="{dsc}">')
    else:
        desc_meta = ""
    url = f"{BASE}/p/{pid}.html"
    page = PAGE.format(
        title=title, desc_meta=desc_meta, page_url=url, image=f"{BASE}/img/{pid}.jpg",
        dest=html.escape(link, quote=True), dest_js=json.dumps(link).replace("<", "\\u003c"))
    (DOCS / "p" / f"{pid}.html").write_text(page, encoding="utf-8")
    if not is_full(uid):
        add_usage(uid, 1)

    await prog.update(3, "☁️ আপলোড করা হচ্ছে...")
    try:
        await asyncio.to_thread(git_push, f"page {pid}")
    except Exception as e:
        if not is_full(uid):
            add_usage(uid, -1)
        await prog.finish("⚠️ লিংক বানানো যায়নি", h(str(e)[:200]))
        return WAIT_PHOTO
    await prog.update(4, "প্রায় শেষ...")

    ctx.user_data.pop("pid", None)
    ctx.user_data.pop("title", None)
    out = []
    if short_shown:
        out += ["✂️ শর্ট লিংক:", code(short_shown), ""]
    out += ["🔗 ফাইনাল লিংক (ট্যাপ করলেই কপি):", code(url), "",
            "📌 যেখানে খুশি পেস্ট করুন", "⏳ লাইভ হতে ১-২ মিনিট লাগতে পারে"]
    await prog.finish("✅ ফাইনাল লিংক রেডি", *out,
                      kb=IKM([[IKB("🌐 Open Link", url=url), IKB("✨ New Link", callback_data="m:new")]]))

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
    await say(msg, "📌 লিংক সেভ", "লিংকের টাইটেল লিখুন", "(যেমন: Avatar মুভি) ✏️")
    return ADD_TITLE


async def add_title(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data["new_title"] = update.message.text.strip()[:60]
    await say(update.message, "📌 লিংক সেভ", "এবার লিংকটা পাঠান 🔗")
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
    await say(m, "✅ লিংক সেভ হয়েছে", f"এখন মোট {len(links)}টা লিংক আছে।")
    if ctx.user_data.get("pid"):
        await ask_link(m, uid)
        return WAIT_LINK
    await say(m, "✨ পরের ধাপ", "ছবি পাঠান 🖼️")
    return WAIT_PHOTO


async def links_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    links = load_links(update.effective_user.id)
    if not links:
        await say(msg, "🔗 My Links", "কোনো লিংক সেভ নেই।", "☰ More → Save Link দিয়ে যোগ করুন।")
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
    await say(update.message, "🎉 পেমেন্ট সফল!", f"প্রিমিয়াম চালু, মেয়াদ {fmt(new)} পর্যন্ত।", "", "এখন ছবি পাঠিয়ে শুরু করুন 🖼️")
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
                 "ছবি পাঠিয়ে শুরু করুন 🖼️")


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


# ================= অ্যাডমিন কমান্ড =================
ABOUT_LINES = [
    "<b>👑 শুধু অ্যাডমিন:</b>",
    "/about — এই তালিকা",
    "/adduser ID — ইউজার যোগ (সীমাহীন)",
    "/removeuser ID — ইউজার সরানো (সব অ্যাক্সেস বন্ধ)",
    "/users — সব ইউজার ও মেয়াদ",
    "/grant ID দিন — হাতে প্রিমিয়াম (যেমন /grant 123456 15)",
    "/revoke ID — প্রিমিয়াম বাতিল",
    "/testchannel — ইনভয়েস চ্যানেল ঠিক আছে কিনা পরীক্ষা",
    "/stop — বট বন্ধ",
    "",
    "<b>👤 সবার জন্য (বাটনেও আছে):</b>",
    "/start — শুরু ও মেনু",
    "/status — আমার প্ল্যান",
    "/premium — প্রিমিয়াম প্ল্যান",
    "/myid — আমার ID",
    "/addlink — লিংক সেভ",
    "/links — সেভ করা লিংক",
    "/cancel — বাতিল",
    "",
    "<b>⌨️ নিচের বাটন:</b> ✨ New Link · 📊 My Plan · 👑 Premium · ☰ More",
    "<b>☰ More:</b> 📌 Save Link · 🔗 My Links · ✏️ Custom Title 💎 · 🆔 My ID · 💬 Support",
    "",
    "<b>💎 প্ল্যান:</b>",
    f"🆓 ফ্রি: দিনে {PUBLIC_DAILY}টা (PUBLIC_DAILY)",
    f"🎁 {FREE_DAYS} দিনের ট্রায়াল: দিনে {FREE_DAILY}টা, {FREE_LINKS}টা সেভ",
    "💎 ১৫ দিন $1 (৳127) · 👑 ১ মাস $2 (৳254)",
    "পেমেন্ট: Stars (অটো, সাথে সাথে চালু) · bKash/Nagad/Binance Pay (ইনভয়েস চ্যানেলে যায়, ✅ Approve চাপলেই চালু)",
]


@admin_only
async def about(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await say(update.effective_message, "🛠 অ্যাডমিন কমান্ড", *ABOUT_LINES)


def _target(ctx):
    try:
        return int(ctx.args[0])
    except Exception:
        return None


@admin_only
async def adduser(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    uid = _target(ctx)
    if not uid:
        await say(msg, "ℹ️ ব্যবহার", "/adduser 123456789")
        return
    d = load_users()
    if uid in d["users"]:
        await say(msg, "ℹ️ আগেই আছে", "এই ইউজার আগেই যোগ করা আছে।")
        return
    d["users"].append(uid)
    save_users(d)
    await asyncio.to_thread(git_push, f"add user {uid}")
    await say(msg, "✅ ইউজার যোগ হয়েছে", f"ID: {uid}")
    await notify(ctx, uid, "✅ অ্যাক্সেস চালু", "আপনাকে বট ব্যবহারের অনুমতি দেওয়া হয়েছে।", "/start চাপুন।")


@admin_only
async def removeuser(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    uid = _target(ctx)
    if not uid:
        await say(msg, "ℹ️ ব্যবহার", "/removeuser 123456789")
        return
    d = load_users()
    found = uid in d["users"] or str(uid) in d["premium"]
    d["users"] = [x for x in d["users"] if x != uid]
    d["premium"].pop(str(uid), None)
    save_users(d)
    await asyncio.to_thread(git_push, f"remove user {uid}")
    await say(msg, "🗑️ ইউজার সরানো" if found else "ℹ️ তালিকায় নেই", f"ID: {uid}")
    if found:
        await notify(ctx, uid, "⛔ অ্যাক্সেস বন্ধ", "আপনার বট অ্যাক্সেস বন্ধ করা হয়েছে।")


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
        lines.append(f"💎 {u} — প্রিমিয়াম, {h(state)}")
    await say(update.effective_message, "👥 ইউজার তালিকা", *(lines or ["কোনো ইউজার নেই। /adduser দিয়ে যোগ করুন।"]))


@admin_only
async def grant_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    try:
        uid, days = int(ctx.args[0]), int(ctx.args[1])
        assert 1 <= days <= 3650
    except Exception:
        await say(msg, "ℹ️ ব্যবহার", "/grant 123456789 15")
        return
    new = grant_premium(uid, days)
    await asyncio.to_thread(git_push, f"grant {uid}")
    await say(msg, "💎 প্রিমিয়াম দেওয়া হয়েছে", f"ID: {uid}", f"মেয়াদ {fmt(new)}")
    await notify(ctx, uid, "💎 প্রিমিয়াম চালু", f"মেয়াদ {fmt(new)} পর্যন্ত।", "/start চাপুন।")


@admin_only
async def revoke_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    uid = _target(ctx)
    if not uid:
        await say(msg, "ℹ️ ব্যবহার", "/revoke 123456789")
        return
    d = load_users()
    had = d["premium"].pop(str(uid), None)
    save_users(d)
    await asyncio.to_thread(git_push, f"revoke {uid}")
    await say(msg, "প্রিমিয়াম বাতিল" if had else "ℹ️ প্রিমিয়াম ছিল না", f"ID: {uid}")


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
    try:
        await app.bot.set_my_commands([
            BotCommand("start", "Start & menu"), BotCommand("addlink", "Save a link"),
            BotCommand("links", "My saved links"), BotCommand("status", "My plan"),
            BotCommand("premium", "Premium plans"), BotCommand("myid", "My ID"),
            BotCommand("cancel", "Cancel"),
        ])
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

    # অ্যাডমিন
    for name, fn in (("about", about), ("adduser", adduser), ("removeuser", removeuser),
                     ("users", users_cmd), ("grant", grant_cmd), ("revoke", revoke_cmd), ("stop", stop),
                     ("testchannel", testchannel)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(approve_cb, pattern=r"^ap:"))
    app.add_handler(CallbackQueryHandler(reject_cb, pattern=r"^rj:"))

    # সবার জন্য ও পেমেন্ট
    for name, fn in (("myid", myid), ("status", status), ("premium", premium), ("links", links_cmd)):
        app.add_handler(CommandHandler(name, fn))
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
            MessageHandler(photo, got_photo),
        ],
        states={
            WAIT_PHOTO: [menu, cbm, MessageHandler(photo, got_photo)],
            WAIT_TITLE: [menu, cbm,
                         CallbackQueryHandler(skip_cb, pattern=r"^skip$"),
                         MessageHandler(text, got_title),
                         MessageHandler(photo, got_photo)],
            WAIT_LINK: [menu, cbm,
                        CallbackQueryHandler(pick, pattern=r"^pick:"),
                        MessageHandler(text, got_link),
                        MessageHandler(photo, got_photo)],
            ADD_TITLE: [menu, cbm, MessageHandler(text, add_title)],
            ADD_URL: [menu, cbm, MessageHandler(text, add_url)],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            CommandHandler("addlink", add_start),
            CommandHandler("start", start),
        ],
    )
    app.add_handler(conv)
    app.add_handler(CommandHandler("cancel", cancel))     # কথোপকথনের বাইরেও কাজ করবে
    app.add_handler(MessageHandler(text, proof_text))      # পেমেন্টের TrxID/Order ID লেখা
    app.add_handler(CallbackQueryHandler(stale_btn, pattern=r"^(pick:|skip$)"))
    app.run_polling()


if __name__ == "__main__":
    main()
