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

def is_fresh(entry, text):
    t = text.lower()
    # reject if it mentions an old year and no current/upcoming year
    if any(y in t for y in OLD_YEARS) and not any(y in t for y in NEW_YEARS):
        return False
    d = entry.get("published_parsed") or entry.get("updated_parsed")
    if not d:
        return False  # no date = can't trust it
    age_days = (time.time() - time.mktime(d)) / 86400
    return age_days <= MAX_AGE_DAYS

# ---- Sources: add or remove freely (any RSS/Atom URL) ----
def gnews(q):
    return "https://news.google.com/rss/search?q=" + requests.utils.quote(q) + "+when:30d&hl=en&gl=NG&ceid=NG:en"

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
    # Scholarship blogs (RSS)
    "Scholarship Positions": "https://scholarship-positions.com/feed/",
    "Opportunity Desk": "https://opportunitydesk.org/feed/",
    "ScholarshipsAds": "https://scholarshipsads.com/feed/",
    "Scholars4Dev": "https://www.scholars4dev.com/feed/",
    "After School Africa": "https://www.afterschoolafrica.com/feed/",
    "Opportunities For Africans": "https://www.opportunitiesforafricans.com/feed/",
    "YouthOp": "https://youthop.com/feed",
    "Scholarship Roar": "https://scholarshiproar.com/feed/",
    # X (Twitter) via Nitter, best effort
    "X: med scholarship": xsearch("fully funded scholarship medicine"),
    "X: MBBS scholarship": xsearch("scholarship MBBS Nigeria"),
    "X: Turkiye/CSC": xsearch("scholarship medicine Turkiye OR CSC OR Hungary 2027"),
}

MED = ["medicine", "medical", "mbbs", "surgery", "health science", "doctor", "clinical", "public health"]
FUND = ["fully funded", "fully-funded", "full scholarship", "full funding", "full tuition", "stipend"]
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
            if r.status_code != 200 or not feed.entries:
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
            if s >= 3 and is_fresh(e, body):
                hits.append((s, title, link, name))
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
    for s, title, link, name in hits[:8]:
        lines.append(f"• <a href=\"{html.escape(link)}\">{html.escape(title)}</a>\n   <i>{html.escape(name)}</i>")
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
                    send(chat, f"Scholarship scout online.\nYour chat id: <code>{chat}</code>\nPut it in Render as OWNER_CHAT_ID.\n\nCommands: /scan /deadlines /status")
                    continue
                if OWNER and chat != str(OWNER):
                    continue
                if txt.startswith("/scan"):
                    send(chat, "Scanning...")
                    if not report(chat, scan()):
                        send(chat, "Nothing new that matches right now.")
                elif txt.startswith("/deadlines"):
                    send(chat, DEADLINES)
                elif txt.startswith("/status"):
                    send(chat, f"Last scan: {state['last_scan']}\nMatches: {state['last_count']}\nSources: {len(SOURCES)}\nNot working last scan: {', '.join(state['failed']) or 'none'}\nEvery {SCAN_HOURS:g}h")
        except Exception as e:
            logging.warning("poll error %s", e)
            time.sleep(5)

app = Flask(__name__)

@app.route("/")
@app.route("/health")
def health():
    return "ok"

if __name__ == "__main__":
    threading.Thread(target=poll_loop, daemon=True).start()
    threading.Thread(target=scanner_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
