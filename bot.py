import os, json, time, threading, logging, html, hashlib
import requests, feedparser
from flask import Flask

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
TOKEN = os.environ["BOT_TOKEN"]
OWNER = os.environ.get("OWNER_CHAT_ID")          # your Telegram chat id
SCAN_HOURS = float(os.environ.get("SCAN_HOURS", "6"))
API = f"https://api.telegram.org/bot{TOKEN}"
SEEN_FILE = "seen.json"
UA = {"User-Agent": "Mozilla/5.0 (scholarship-bot)"}
MAX_AGE_DAYS = int(os.environ.get("MAX_AGE_DAYS", "45"))
OLD_YEARS = ["2019", "2020", "2021", "2022", "2023", "2024", "2025"]
NEW_YEARS = ["2026", "2027", "2028"]

SKIP = ["postdoc", "post-doc", "postdoctoral", "faculty position", "professor", "lecturer"]

def is_fresh(entry, text):
    t = text.lower()
    if any(k in t for k in SKIP):
        return False
    # reject if it mentions an old year and no current/upcoming year
    if any(y in t for y in OLD_YEARS) and not any(y in t for y in NEW_YEARS):
        return False
    d = entry.get("published_parsed") or entry.get("updated_parsed")
    if not d:
        return False  # no date = can't trust it
    age_days = (time.time() - time.mktime(d)) / 86400
    return age_days <= MAX_AGE_DAYS

# ---- Sources: add or remove freely (any RSS/Atom URL) ----
def gnews(q, days=30):
    return "https://news.google.com/rss/search?q=" + requests.utils.quote(q) + f"+when:{days}d&hl=en&gl=NG&ceid=NG:en"

NITTER = os.environ.get("NITTER_BASE", "https://nitter.net")

def xsearch(q):
    return NITTER + "/search/rss?f=tweets&q=" + requests.utils.quote(q)

SOURCES = {
    # Google News: general + program-specific
    "GNews: MBBS funded": gnews("fully funded scholarship medicine international students"),
    "GNews: Nigerians med": gnews("scholarship Nigerian students study medicine abroad"),
    "GNews: Africa med": gnews("scholarship African students medicine MBBS fully funded"),
    "GNews: gov scholarships": gnews("government scholarship international students 2027 undergraduate medicine"),
    "GNews: postgrad med": gnews("fully funded scholarship medical doctors masters PhD 2027"),
    "GNews: Turkiye Burslari": gnews("Turkiye Burslari 2027 scholarship"),
    "GNews: CSC China": gnews("Chinese Government Scholarship 2027 international students"),
    "GNews: Hungary": gnews("Stipendium Hungaricum 2027"),
    "GNews: Korea GKS": gnews("Global Korea Scholarship GKS 2027"),
    "GNews: Chevening/Commonwealth": gnews("Chevening Commonwealth scholarship 2027 Nigeria"),
    "GNews: study medicine abroad": gnews("study medicine abroad scholarship international students"),
    "GNews: MBBS deadline": gnews("medical school scholarship application open international students"),
    # Research internships (parasitology / entomology / tropical)
    "GNews: parasitology intern": gnews("summer research internship parasitology international students"),
    "GNews: malaria intern": gnews("malaria research internship international undergraduate funded"),
    "GNews: tropical med fellowship": gnews("tropical medicine research fellowship African students"),
    "GNews: vector entomology": gnews("vector biology entomology internship international students"),
    "GNews: global health intern": gnews("global health research internship undergraduate 2027 international"),
    # Scholarship blogs (RSS)
    "Opportunity Desk": "https://opportunitydesk.org/feed/",
    "Scholars4Dev": "https://www.scholars4dev.com/feed/",
    "After School Africa": "https://www.afterschoolafrica.com/feed/",
    "Opportunities For Africans": "https://www.opportunitiesforafricans.com/feed/",
    "Scholarship Roar": "https://scholarshiproar.com/feed/",
}

MED = ["medicine", "medical", "mbbs", "surgery", "health science", "doctor", "clinical", "public health"]
FUND = ["fully funded", "fully-funded", "full scholarship", "full funding", "full tuition", "stipend"]
RES_TOPIC = ["parasit", "malaria", "entomolog", "vector biology", "tropical medicine", "tropical disease",
             "neglected tropical", "infectious disease", "global health", "infection biology"]
RES_TYPE = ["internship", "studentship", "research placement", "summer research", "research fellowship",
            "research programme", "research program", "summer school", "traineeship", "visiting student"]

def is_research(text):
    t = text.lower()
    return any(k in t for k in RES_TOPIC) and any(k in t for k in RES_TYPE)

ELIG = ["nigeria", "african", "africa", "international students", "all nationalities", "developing countries"]

DEADLINES = """<b>Programs to watch</b> (typical windows, <i>verify on official sites</i>)

• Turkiye Burslari: usually Jan–Feb. Full tuition, housing, stipend. Undergrad incl. medicine.
• Chinese Government Scholarship (CSC): usually Jan–Apr. Varies by route.
• Stipendium Hungaricum: usually Jan–Feb. Goes through your home country's nominating body.
• Korean GKS: embassy route usually Feb–Mar, university route Sep–Oct.
• Chevening / Commonwealth / Fulbright: postgrad only, usually Aug–Nov.

Most undergrad medicine routes want you already admitted or in the right field, so start preparing documents early."""

def load_seen():
    try:
        return set(json.load(open(SEEN_FILE)))
    except Exception:
        return set()

def save_seen(s):
    try:
        json.dump(list(s)[-3000:], open(SEEN_FILE, "w"))
    except Exception as e:
        logging.warning("save failed %s", e)

seen = load_seen()
state = {"last_scan": "never", "last_count": 0, "failed": []}

def send(chat, text):
    try:
        requests.post(f"{API}/sendMessage", json={
            "chat_id": chat, "text": text[:4000], "parse_mode": "HTML",
            "disable_web_page_preview": True}, timeout=20)
    except Exception as e:
        logging.warning("send failed %s", e)

def score(text):
    t = text.lower()
    if not any(k in t for k in MED):
        return 0
    return 2 + 2 * any(k in t for k in FUND) + any(k in t for k in ELIG)

def scan():
    hits = []
    state["failed"] = []
    for name, url in SOURCES.items():
        try:
            r = requests.get(url, headers=UA, timeout=20)
            feed = feedparser.parse(r.content)
            if r.status_code != 200:
                state["failed"].append(name)
                continue
        except Exception as e:
            logging.warning("%s failed: %s", name, e)
            state["failed"].append(name)
            continue
        for e in feed.entries[:30]:
            title = e.get("title", "")
            link = e.get("link", "")
            uid = hashlib.md5(link.encode()).hexdigest()
            if not link or uid in seen:
                continue
            body = title + " " + e.get("summary", "")
            s = score(body)
            res = is_research(body)
            if (s >= 3 or res) and is_fresh(e, body):
                tag = "🔬 Research" if (res and s < 3) else "🎓 Scholarship"
                hits.append((max(s, 3), title, link, name, tag))
            seen.add(uid)
    save_seen(seen)
    hits.sort(reverse=True)
    state["last_scan"] = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    state["last_count"] = len(hits)
    return hits

def report(chat, hits):
    if not hits:
        return False
    lines = ["<b>New scholarship leads</b>\n"]
    for s, title, link, name, tag in hits[:8]:
        lines.append(f"{tag}\n• <a href=\"{html.escape(link)}\">{html.escape(title)}</a>\n   <i>{html.escape(name)}</i>")
    send(chat, "\n".join(lines))
    return True

def scanner_loop():
    while True:
        try:
            if OWNER:
                report(OWNER, scan())
        except Exception as e:
            logging.warning("scan loop error %s", e)
        time.sleep(SCAN_HOURS * 3600)

def poll_loop():
    offset = 0
    while True:
        try:
            r = requests.get(f"{API}/getUpdates", params={"offset": offset, "timeout": 30}, timeout=40).json()
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                m = u.get("message") or {}
                chat = str(m.get("chat", {}).get("id", ""))
                txt = (m.get("text") or "").strip().lower()
                if not txt.startswith("/"):
                    continue
                if txt.startswith("/start"):
                    send(chat, f"Scholarship scout online.\nYour chat id: <code>{chat}</code>\nPut it in Render as OWNER_CHAT_ID.\n\nCommands: /scan /today /deadlines /status")
                    continue
                if OWNER and chat != str(OWNER):
                    continue
                if txt.startswith("/scan"):
                    send(chat, "Scanning...")
                    if not report(chat, scan()):
                        send(chat, "Nothing new that matches right now.")
                elif txt.startswith("/today"):
                    parts = txt.split()
                    n = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else DIGEST_COUNT
                    send_digest(chat, n)
                elif txt.startswith("/deadlines"):
                    send(chat, DEADLINES)
                elif txt.startswith("/status"):
                    send(chat, f"Last scan: {state['last_scan']}\nMatches: {state['last_count']}\nSources: {len(SOURCES)}\nNot working last scan: {', '.join(state['failed']) or 'none'}\nEvery {SCAN_HOURS:g}h")
        except Exception as e:
            logging.warning("poll error %s", e)
            time.sleep(5)

# ================= DAILY CONTENT DIGEST =================
import re, random
DIGEST_COUNT = int(os.environ.get("DIGEST_COUNT", "7"))        # 3 to 7
DIGEST_HOUR_UTC = int(os.environ.get("DIGEST_HOUR_UTC", "6"))  # 6 UTC = 7am Nigeria
CHANNEL_IDS = [c.strip() for c in os.environ.get("CHANNEL_IDS", "").split(",") if c.strip()]
CONTENT_FILE = "content_seen.json"
AVOID = ["parasit"]   # topics to leave out

def g(q): return gnews(q, 3)

CONTENT = {
    "breakthrough": [g("medical breakthrough new treatment"), g("clinical trial results new drug")],
    "neurology": [g("neurology new study brain stroke Alzheimer"), g("epilepsy OR migraine OR Parkinson new research")],
    "cancer": [g("cancer new research treatment study"), g("cancer screening early detection new")],
    "diabetes": [g("diabetes new research treatment"), g("obesity OR hypertension new study")],
    "heart": [g("cardiology new study heart"), g("stroke OR cholesterol new research")],
    "mental": [g("mental health depression anxiety new study")],
    "women_child": [g("pregnancy maternal health new study"), g("pediatrics children health new research")],
    "surgery_er": [g("surgery new technique robotic"), g("emergency medicine new guidelines")],
    "infection": [g("vaccine new study infectious disease"), g("antibiotic resistance new research"), g("HIV OR tuberculosis new research")],
    "nutrition": [g("nutrition diet new study health"), g("sleep OR exercise new study health")],
    "ai_med": [g("artificial intelligence medicine diagnosis new")],
    "africa": [g("Nigeria health news medical"), g("Africa health research medicine")],
    "feeds": ["https://www.sciencedaily.com/rss/health_medicine.xml",
              "https://medicalxpress.com/rss-feed/medicine-news/",
              "https://www.who.int/rss-feeds/news-english.xml"],
    "video": ["https://www.youtube.com/feeds/videos.xml?channel_id=" + c for c in CHANNEL_IDS],
}
TAGS = {
    "breakthrough": "#medicalbreakthrough #medicine #health #science",
    "neurology": "#neurology #brainhealth #medicine #medicalnews",
    "cancer": "#cancer #oncology #medicine #medicalnews",
    "diabetes": "#diabetes #bloodpressure #health #medicine",
    "heart": "#cardiology #hearthealth #medicine #medicalnews",
    "mental": "#mentalhealth #psychiatry #health #medicine",
    "women_child": "#womenshealth #pediatrics #pregnancy #medicine",
    "surgery_er": "#surgery #emergencymedicine #medicine #medstudent",
    "infection": "#infectiousdisease #vaccines #globalhealth #medicine",
    "nutrition": "#nutrition #healthylifestyle #health #medicine",
    "ai_med": "#AIinMedicine #healthtech #medicine #future",
    "africa": "#africahealth #nigeria #medicine #health",
    "feeds": "#medicine #health #medicalnews #science",
    "video": "#medicine #health #medicalnews",
}

def load_cs():
    try:
        return set(json.load(open(CONTENT_FILE)))
    except Exception:
        return set()

content_seen = load_cs()

def clean(t, n=320):
    t = html.unescape(re.sub(r"<[^>]+>", " ", t or ""))
    t = re.sub(r"\s+", " ", t).strip()
    return (t[:n].rsplit(" ", 1)[0] + "...") if len(t) > n else t

def collect():
    buckets = {}
    for cat, urls in CONTENT.items():
        items, max_age = [], (7 if cat == "video" else 3)
        for url in urls:
            try:
                r = requests.get(url, headers=UA, timeout=20)
                feed = feedparser.parse(r.content)
            except Exception:
                continue
            for e in feed.entries[:25]:
                d = e.get("published_parsed") or e.get("updated_parsed")
                if not d or (time.time() - time.mktime(d)) / 86400 > max_age:
                    continue
                link, title = e.get("link", ""), e.get("title", "")
                summ = clean(e.get("summary", "") or e.get("media_description", ""))
                if any(a in (title + summ).lower() for a in AVOID):
                    continue
                uid = hashlib.md5(link.encode()).hexdigest()
                if not link or uid in content_seen:
                    continue
                items.append((uid, title, link, summ, cat))
        random.shuffle(items)
        buckets[cat] = items
    return buckets

def pick(buckets, n):
    chosen = []
    order = [c for c in buckets if c != "video"]
    random.shuffle(order)
    if buckets.get("video"):
        order.insert(1, "video")   # keep videos near the top
    while len(chosen) < n and any(buckets.values()):
        for cat in order:
            if buckets.get(cat) and len(chosen) < n:
                chosen.append(buckets[cat].pop(0))
    return chosen

def script(title, summ):
    sents = [s for s in re.split(r"(?<=[.!?])\s+", summ) if len(s) > 25]
    p1 = sents[0] if sents else title
    p2 = sents[1] if len(sents) > 1 else "Read the full study before drawing conclusions."
    return (f"HOOK (0-3s): {title}\nPOINT 1 (3-15s): {p1}\nPOINT 2 (15-28s): {p2}\n"
            f"CTA (28-35s): Follow for daily medical updates. Would you want to know more?")


# ---------- Optional: Gemini rewrite (set GEMINI_API_KEY in Render) ----------
GEMINI_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
STYLE_NOTE = os.environ.get("STYLE_NOTE", "")

def ai_rewrite(title, summ, cat):
    if not GEMINI_KEY:
        return None
    prompt = (
        "You write for a Nigerian medical-information social page run by a medical student. "
        "Rewrite the news below into (1) a short Facebook/X text post and (2) a 35-second Reel voiceover script.\n"
        "Rules:\n- Use ONLY facts in the text below. Never invent numbers, quotes or claims.\n"
        "- If it is an early, small or animal study, say so plainly.\n"
        "- Plain conversational English, short sentences, contractions. Sound like a real person talking.\n"
        "- No hype words (game-changer, revolutionary, groundbreaking, delve, unlock, in today's world). No em dashes. Max one emoji.\n"
        "- Post: 3 to 5 short sentences, end with a simple question, then 3 to 4 hashtags, then the line: General information, not medical advice.\n"
        "- Script: a hook line, 2 or 3 short points, a closing line.\n"
        f"{STYLE_NOTE}\n"
        "Reply in exactly this format:\nPOST:\n<text>\nSCRIPT:\n<text>\n\n"
        f"Topic area: {cat}\nTitle: {title}\nText: {summ}"
    )
    try:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
            headers={"x-goog-api-key": GEMINI_KEY, "Content-Type": "application/json"},
            json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=45)
        out = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        if "SCRIPT:" not in out:
            return None
        post, scr = out.split("SCRIPT:", 1)
        return post.replace("POST:", "").strip(), scr.strip()
    except Exception as e:
        logging.warning("gemini failed %s", e)
        return None

def send_digest(chat, n):
    n = max(1, min(n, 7))
    items = pick(collect(), n)
    if not items:
        send(chat, "No fresh medical stories found right now. Try /today again later.")
        return
    send(chat, f"<b>Your content pack: {len(items)} drops</b>\nTap any caption or script to copy it.")
    for i, (uid, title, link, summ, cat) in enumerate(items, 1):
        content_seen.add(uid)
        if cat == "video":
            send(chat, (f"<b>{i}. 🎥 {html.escape(title)}</b>\n🔗 <a href=\"{html.escape(link)}\">Watch for reference</a>\n\n"
                        f"Use it as inspiration: make your own explainer on this topic. Don't re-upload the clip.\n\n"
                        f"<code>{html.escape('🎥 ' + title + chr(10) + chr(10) + TAGS['video'])}</code>"))
        else:
            yt = "https://www.youtube.com/results?search_query=" + requests.utils.quote(title[:80])
            caption = f"🚨 {title}\n\n{summ[:260]}\n\nWhat do you think? 👇\n\n{TAGS[cat]}"
            scr = script(title, summ)
            rew = ai_rewrite(title, summ, cat)
            if rew:
                caption, scr = rew
            send(chat, (f"<b>{i}. {html.escape(title)}</b>\n<i>{cat.replace('_', ' ')}</i>\n"
                        f"🔗 <a href=\"{html.escape(link)}\">Source</a>  |  🎥 <a href=\"{html.escape(yt)}\">Find videos</a>\n\n"
                        f"📝 <b>Text post:</b>\n<code>{html.escape(caption)}</code>\n\n"
                        f"🎬 <b>Reel script:</b>\n<code>{html.escape(scr)}</code>"))
        time.sleep(1)
    try:
        json.dump(list(content_seen)[-3000:], open(CONTENT_FILE, "w"))
    except Exception:
        pass

def digest_loop():
    while True:
        now = time.gmtime()
        wait = ((DIGEST_HOUR_UTC - now.tm_hour) % 24) * 3600 - now.tm_min * 60 - now.tm_sec
        if wait <= 60:
            wait += 24 * 3600
        time.sleep(wait)
        try:
            if OWNER:
                send_digest(OWNER, DIGEST_COUNT)
        except Exception as e:
            logging.warning("digest error %s", e)
# ========================================================

app = Flask(__name__)

@app.route("/")
@app.route("/health")
def health():
    return "ok"

if __name__ == "__main__":
    threading.Thread(target=poll_loop, daemon=True).start()
    threading.Thread(target=scanner_loop, daemon=True).start()
    threading.Thread(target=digest_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
