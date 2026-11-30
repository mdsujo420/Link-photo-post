import os, json, html, time, secrets, subprocess, asyncio, urllib.request, urllib.parse
from pathlib import Path
from telegram import Update
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler,
    ConversationHandler, ContextTypes, filters,
)

TOKEN = os.environ["BOT_TOKEN"]
ALLOWED = os.environ.get("ALLOWED_USER_ID", "").strip()      # শুধু আপনার Telegram ID
OWNER, NAME = os.environ.get("GITHUB_REPOSITORY", "user/repo").split("/")
BASE = os.environ.get("SITE_BASE") or f"https://{OWNER}.github.io/{NAME}"
SHORTEN = os.environ.get("SHORTEN", "1") != "0"      # 0 দিলে মুভি লিংক শর্ট হবে না
RUN_MINUTES = min(int(os.environ.get("RUN_MINUTES") or 240), 340)

DOCS = Path("docs")
(DOCS / "p").mkdir(parents=True, exist_ok=True)
(DOCS / "img").mkdir(parents=True, exist_ok=True)
(DOCS / ".nojekyll").touch()

USER = filters.User(user_id=int(ALLOWED)) if ALLOWED else filters.ALL
WAIT_PHOTO, WAIT_LINK = range(2)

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


def git_push(msg):
    def run(*a):
        return subprocess.run(a, check=True, capture_output=True, text=True)
    run("git", "add", "docs")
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
    """মুভি সাইটের লিংক ফ্রি শর্টনার দিয়ে ছোট করে। সব ব্যর্থ হলে আসল লিংকই ফেরত দেয়।"""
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


def wait_live(url, tries=36):
    for _ in range(tries):
        try:
            if urllib.request.urlopen(url, timeout=10).status == 200:
                return True
        except Exception:
            pass
        time.sleep(5)
    return False


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("ছবি পাঠান 🖼️ (ছবির ক্যাপশনে লিখলে সেটা কার্ডের শিরোনাম হবে)")
    return WAIT_PHOTO


async def got_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    if m.photo:
        ctx.user_data["file_id"] = m.photo[-1].file_id
    elif m.document and (m.document.mime_type or "").startswith("image/"):
        ctx.user_data["file_id"] = m.document.file_id
    else:
        await m.reply_text("এটা ছবি নয়, ছবি পাঠান")
        return WAIT_PHOTO
    ctx.user_data["caption"] = (m.caption or "").strip()
    await m.reply_text("এবার লিংক পাঠান 🔗")
    return WAIT_LINK


async def got_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.message
    link = (m.text or "").strip()
    if not link.startswith(("http://", "https://")):
        await m.reply_text("লিংক https:// দিয়ে শুরু হতে হবে, আবার পাঠান")
        return WAIT_LINK

    if SHORTEN:
        short = await asyncio.to_thread(shorten, link)
        if short != link:
            await m.reply_text(f"✂️ শর্ট লিংক: {short}", disable_web_page_preview=True)
        link = short

    pid = secrets.token_urlsafe(6).replace("-", "a").replace("_", "b")
    f = await ctx.bot.get_file(ctx.user_data["file_id"])
    await f.download_to_drive(DOCS / "img" / f"{pid}.jpg")

    cap = ctx.user_data.get("caption", "")
    lines = cap.splitlines()
    # ক্যাপশন না দিলে কার্ডে "Watch Now" দেখাবে (বদলাতে চাইলে নিচের লেখাটা এডিট করুন)
    title = html.escape(lines[0]) if lines else "Watch Now"
    if len(lines) > 1:
        d = html.escape(" ".join(lines[1:]))
        desc_meta = (f'<meta property="og:description" content="{d}">\n'
                     f'<meta name="twitter:description" content="{d}">')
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

    await m.reply_text("⏳ লিংক বানাচ্ছি...")
    await asyncio.to_thread(git_push, f"add {pid}")
    await m.reply_text(url, disable_web_page_preview=True)
    await m.reply_text("লিংকটা কপি করে যেখানে খুশি পেস্ট করুন। লাইভ হতে ১-২ মিনিট লাগতে পারে, হলে জানাবো।")

    if await asyncio.to_thread(wait_live, url):
        await m.reply_text("✅ লিংক লাইভ হয়েছে। আরেকটা করতে ছবি পাঠান।")
    else:
        await m.reply_text("⚠️ এখনো লাইভ হয়নি। Pages চালু আছে কিনা দেখুন, আরেকটু পরে চেষ্টা করুন।")
    return WAIT_PHOTO


async def cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    await update.message.reply_text("বাতিল। নতুন করতে ছবি পাঠান।")
    return ConversationHandler.END


async def stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🛑 বট বন্ধ হচ্ছে। আবার চালাতে GitHub Actions থেকে Run করুন।")
    os._exit(0)


async def auto_stop(ctx: ContextTypes.DEFAULT_TYPE):
    if ALLOWED:
        await ctx.bot.send_message(int(ALLOWED), "⏰ সময় শেষ, বট বন্ধ হচ্ছে। আবার চালাতে Actions থেকে Run করুন।")
    os._exit(0)


async def on_start(app):
    if ALLOWED:
        await app.bot.send_message(
            int(ALLOWED), f"✅ বট চালু হয়েছে, প্রায় {RUN_MINUTES} মিনিট চলবে। ছবি পাঠান।")


def main():
    app = ApplicationBuilder().token(TOKEN).post_init(on_start).build()
    app.job_queue.run_once(auto_stop, RUN_MINUTES * 60)
    conv = ConversationHandler(
        entry_points=[
            CommandHandler("start", start, filters=USER),
            MessageHandler((filters.PHOTO | filters.Document.IMAGE) & USER, got_photo),
        ],
        states={
            WAIT_PHOTO: [MessageHandler((filters.PHOTO | filters.Document.IMAGE) & USER, got_photo)],
            WAIT_LINK: [MessageHandler(filters.TEXT & ~filters.COMMAND & USER, got_link)],
        },
        fallbacks=[CommandHandler("cancel", cancel, filters=USER)],
    )
    app.add_handler(CommandHandler("stop", stop, filters=USER))
    app.add_handler(conv)
    app.run_polling()


if __name__ == "__main__":
    main()
