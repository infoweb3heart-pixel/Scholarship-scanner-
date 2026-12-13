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

def send(chat, text, markup=None):
    try:
        body = {"chat_id": chat, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
        if markup:
            body["reply_markup"] = markup
        requests.post(f"{API}/sendMessage", json=body, timeout=20)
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

import random
import live

DIGEST_HOUR_UTC = int(os.environ.get("DIGEST_HOUR_UTC", "6"))   # 6 UTC = 7am Nigeria

SECTION_CMDS = {"/myth": "myth", "/mnemonic": "mnemonic", "/symptom": "symptom", "/firstaid": "firstaid", "/drug": "drug",
                "/lab": "lab", "/anatomy": "anatomy", "/case": "case", "/forensic": "forensic", "/entomology": "entomology",
                "/parasite": "parasite", "/heart": "heart", "/brain": "brain", "/cancer": "cancer", "/diabetes": "diabetes",
                "/mental": "mental", "/infection": "infection", "/surgery": "surgery", "/womenchild": "women_child",
                "/nutrition": "nutrition", "/breakthrough": "breakthrough", "/africa": "africa", "/history": "history"}

COMMAND_MENU = [("menu", "All sections"), ("myth", "Myth vs fact"), ("mnemonic", "Memory tricks"), ("symptom", "Warning signs"),
                ("firstaid", "First aid"), ("drug", "Drug of the day"), ("lab", "Tests explained"), ("anatomy", "Anatomy"),
                ("case", "Case of the day"), ("history", "Medical history"), ("forensic", "Forensic entomology"),
                ("entomology", "Insects and disease"), ("parasite", "Parasitology"), ("heart", "Heart"), ("brain", "Brain"),
                ("cancer", "Cancer"), ("diabetes", "Diabetes"), ("mental", "Mental health"), ("infection", "Infection and vaccines"),
                ("surgery", "Surgery and emergency"), ("womenchild", "Women and children"), ("nutrition", "Nutrition"),
                ("breakthrough", "Breakthroughs"), ("africa", "Africa and Nigeria"), ("info", "Look up any topic"),
                ("scan", "Scholarship scan"), ("deadlines", "Scholarship programs"), ("status", "Bot status"), ("test", "Test data sources")]

PENDING = {}   # button token -> (section, ref)

def setup_commands():
    """Wipes the old command list and sets the new one, so the / menu is always current."""
    try:
        requests.post(f"{API}/deleteMyCommands", timeout=15)
        requests.post(f"{API}/setMyCommands", json={"commands": [{"command": c, "description": d} for c, d in COMMAND_MENU]}, timeout=15)
    except Exception as e:
        logging.warning("setMyCommands failed %s", e)

def menu_markup():
    keys = list(live.SECTIONS)
    btns = [{"text": f"{live.SECTIONS[k]['emoji']} {live.SECTIONS[k]['label']}", "callback_data": f"s:{k}"} for k in keys]
    return {"inline_keyboard": [btns[i:i + 2] for i in range(0, len(btns), 2)]}

def send_menu(chat, greeting="Pick a section:"):
    send(chat, f"<b>{greeting}</b>", menu_markup())

def send_topics(chat, section):
    s = live.SECTIONS[section]
    send(chat, f"{s['emoji']} <b>{s['label']}</b>\nLooking for live topics...")
    cands = live.candidates(section)
    if not cands:
        reason = "; ".join(live.errors[:3]) or "the source answered but had nothing"
        send(chat, f"Couldn't find topics.\nReason: {html.escape(reason)}\nSend /test to check every source.")
        return
    if len(PENDING) > 800:
        PENDING.clear()
    rows = []
    for c in cands:
        tok = format(random.getrandbits(40), "x")
        PENDING[tok] = (section, c["ref"])
        rows.append([{"text": c["label"][:60], "callback_data": f"t:{tok}"}])
    rows.append([{"text": "🔄 Other topics", "callback_data": f"s:{section}"}, {"text": "📋 Menu", "callback_data": "menu"}])
    send(chat, f"{s['emoji']} <b>{s['label']}</b>\nTap a topic to get the full post:", {"inline_keyboard": rows})

def send_post(chat, tok):
    if tok not in PENDING:
        send(chat, "That button expired. Open the section again.")
        return
    section, ref = PENDING[tok]
    send(chat, "Building the post...")
    try:
        res = live.build_post(section, ref)
        answer = None
        if section == "case":
            (text, links), answer = res
        else:
            text, links = res
    except Exception as e:
        logging.warning("build_post failed %s", e)
        send(chat, f"Couldn't build that one.\nReason: {html.escape(live.why(e))}\nTry another topic, or send /test.")
        return
    src = " | ".join(f"<a href=\"{html.escape(l)}\">Source {i}</a>" for i, l in enumerate(links, 1))
    nav = {"inline_keyboard": [[{"text": "⬅️ More topics", "callback_data": f"s:{section}"}, {"text": "📋 Menu", "callback_data": "menu"}]]}
    send(chat, f"<code>{html.escape(text)}</code>\n\n🔗 {src}\nCheck facts with the source before posting.", nav)
    if answer:
        send(chat, f"✅ Answer (tap to reveal): <tg-spoiler>{html.escape(answer)}</tg-spoiler>\nPost it next so people can compare.")

def tg_call(method, **data):
    try:
        requests.post(f"{API}/{method}", json=data, timeout=10)
    except Exception:
        pass

def handle_callback(cq):
    chat = str(cq["message"]["chat"]["id"])
    tg_call("answerCallbackQuery", callback_query_id=cq["id"])
    if OWNER and chat != str(OWNER):
        return
    data = cq.get("data", "")
    if data == "menu":
        send_menu(chat)
    elif data.startswith("s:") and data[2:] in live.SECTIONS:
        send_topics(chat, data[2:])
    elif data.startswith("t:"):
        send_post(chat, data[2:])

HELP = ("Medical content bot + scholarship scout.\nYour chat id: <code>{chat}</code> (put it in Render as OWNER_CHAT_ID)\n\n"
        "Send /menu, pick a section, then tap a topic to get the full post with its source link.\n"
        "/info topic looks anything up. /scan and /deadlines are for scholarships.")

def poll_loop():
    offset = 0
    while True:
        try:
            r = requests.get(f"{API}/getUpdates", params={"offset": offset, "timeout": 30}, timeout=40).json()
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                if u.get("callback_query"):
                    handle_callback(u["callback_query"])
                    continue
                m = u.get("message") or {}
                chat = str(m.get("chat", {}).get("id", ""))
                txt = (m.get("text") or "").strip().lower()
                if not txt.startswith("/"):
                    continue
                cmd = txt.split()[0].split("@")[0]
                if cmd == "/start":
                    send(chat, HELP.format(chat=chat))
                    if not OWNER or chat == str(OWNER):
                        send_menu(chat)
                    continue
                if OWNER and chat != str(OWNER):
                    continue
                if cmd == "/menu":
                    send_menu(chat)
                elif cmd in SECTION_CMDS:
                    send_topics(chat, SECTION_CMDS[cmd])
                elif cmd == "/info":
                    q = txt[5:].strip()
                    send(chat, live.lookup(q) if len(q) > 2 else "Use: /info topic, for example /info forensic entomology")
                elif cmd == "/scan":
                    send(chat, "Scanning...")
                    if not report(chat, scan()):
                        send(chat, "Nothing new that matches right now.")
                elif cmd == "/deadlines":
                    send(chat, DEADLINES)
                elif cmd == "/test":
                    send(chat, "Testing every source...")
                    send(chat, live.selftest())
                elif cmd == "/status":
                    send(chat, (f"Scholarship scan: {state['last_scan']}, matches {state['last_count']}\n"
                                f"Scholarship sources down: {', '.join(state['failed']) or 'none'}\n"
                                f"Last content topics that failed: {', '.join(live.errors) or 'none'}"))
        except Exception as e:
            logging.warning("poll error %s", e)
            time.sleep(5)

def digest_loop():
    while True:
        now = time.gmtime()
        wait = ((DIGEST_HOUR_UTC - now.tm_hour) % 24) * 3600 - now.tm_min * 60 - now.tm_sec
        if wait <= 60:
            wait += 24 * 3600
        time.sleep(wait)
        try:
            if OWNER:
                send_menu(OWNER, "Good morning. Pick a section for today's posts:")
        except Exception as e:
            logging.warning("digest error %s", e)

app = Flask(__name__)

@app.route("/")
@app.route("/health")
def health():
    return "ok"

if __name__ == "__main__":
    setup_commands()
    threading.Thread(target=poll_loop, daemon=True).start()
    threading.Thread(target=scanner_loop, daemon=True).start()
    threading.Thread(target=digest_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
