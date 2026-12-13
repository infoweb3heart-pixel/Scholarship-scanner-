"""Section engine. Nothing here is a finished post. For each section the bot finds live topics
(Wikipedia search, Europe PMC research, Google News), you pick one, and the full post is built
from the real source with its link."""
import re, time, html, random, datetime, logging
from urllib.parse import quote
import requests, feedparser

UA = {"User-Agent": "MedContentBot/1.0 (https://scholarship-scanner-v0s7.onrender.com; personal study project)"}
from concurrent.futures import ThreadPoolExecutor
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
WIKI_API = "https://en.wikipedia.org/w/api.php"
errors = []

def _get(url, params=None, timeout=25):
    last = None
    for attempt in range(2):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            r.raise_for_status()
            return r
        except Exception as e:
            last = e
            time.sleep(1)
    raise last

def why(e):
    return f"{type(e).__name__}: {str(e)[:90]}"

def safe(label, fn, *a, **k):
    """Run one source. A failure is recorded with its reason and never kills the others."""
    try:
        return fn(*a, **k)
    except Exception as e:
        errors.append(f"{label} -> {why(e)}")
        logging.warning("%s failed: %s", label, e)
        return []

def clean(t, n=None):
    t = html.unescape(re.sub(r"<[^>]+>", " ", t or ""))
    t = re.sub(r"\s+", " ", t).strip()
    if n and len(t) > n:
        t = t[:n].rsplit(" ", 1)[0] + "..."
    return t

def sentences(t):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean(t)) if len(s.strip()) > 20]

def first_sents(t, n=3, limit=650):
    out, size = [], 0
    for s in sentences(t)[:n]:
        if size + len(s) > limit and out:
            break
        out.append(s)
        size += len(s)
    return " ".join(out)

# ---------------- Wikipedia ----------------
def wiki_search(q, limit=3):
    r = _get(WIKI_API, {"action": "query", "list": "search", "srsearch": q, "format": "json", "srlimit": limit}).json()
    return [h["title"] for h in r.get("query", {}).get("search", [])]

def wiki_article(title):
    r = _get(WIKI_API, {"action": "query", "prop": "extracts|info", "explaintext": 1, "titles": title, "redirects": 1,
                        "inprop": "url", "format": "json"}).json()
    page = next(iter(r["query"]["pages"].values()))
    txt = "\n" + (page.get("extract") or "")
    parts = re.split(r"\n={2,}\s*(.+?)\s*={2,}\n", txt)
    secs = {}
    for i in range(1, len(parts) - 1, 2):
        name = parts[i].strip().lower()
        secs[name] = secs.get(name, "") + " " + parts[i + 1]
    return {"title": page.get("title", title), "url": page.get("fullurl", ""), "intro": parts[0], "secs": secs}

def find_section(secs, keys):
    for k in keys:
        for name, text in secs.items():
            if k in name and len(clean(text)) > 80:
                return text
    return ""

# ---------------- Europe PMC / news ----------------
def epmc(query, n=5, sort="P_PDATE_D desc", days=None):
    q = f"({query}) AND HAS_ABSTRACT:Y"
    if days:
        today = datetime.date.today()
        q += f" AND (FIRST_PDATE:[{today - datetime.timedelta(days=days)} TO {today}])"
    res = _get(EPMC, {"query": q, "format": "json", "resultType": "core", "pageSize": n, "sort": sort}).json()
    out = []
    for x in res.get("resultList", {}).get("result", []):
        link = f"https://doi.org/{x['doi']}" if x.get("doi") else (
            f"https://pubmed.ncbi.nlm.nih.gov/{x['pmid']}/" if x.get("pmid") else "")
        ab = clean(x.get("abstractText", ""), 1500)
        if link and len(ab) > 150:
            out.append({"title": clean(x.get("title", "")), "abstract": ab, "link": link,
                        "meta": f"{x.get('journalTitle', '')} ({x.get('pubYear', '')})".strip()})
    return out

def news(q, n=4):
    url = "https://news.google.com/rss/search?q=" + quote(q + " when:3d") + "&hl=en&gl=NG&ceid=NG:en"
    feed = feedparser.parse(_get(url).content)
    out = []
    for e in feed.entries[:15]:
        d = e.get("published_parsed")
        if d and (time.time() - time.mktime(d)) / 86400 <= 3 and e.get("link"):
            out.append({"title": clean(e.get("title", "")), "link": e["link"], "meta": (e.get("source") or {}).get("title", "")})
        if len(out) >= n:
            break
    return out

# ---------------- sections ----------------
# kind "wiki": topics come from Wikipedia search of the seeds, post built from article sections
# kind "latest": topics are newest research papers + news headlines
# kind "case": real case reports from Europe PMC (title hidden as the answer)
SECTIONS = {
"myth": {"label": "Myth vs fact", "emoji": "❌", "kind": "wiki", "mode": "myth", "per": 2,
    "seeds": ["misconceptions about hypertension", "misconceptions about diabetes", "misconceptions about epilepsy",
              "misconceptions about HIV/AIDS", "misconceptions about sickle cell disease", "misconceptions about vaccines",
              "misconceptions about antibiotics", "common misconceptions health", "misconceptions about cancer"],
    "tags": "#healthmyths #mythbusting #medicine #health", "disclaimer": True},
"mnemonic": {"label": "Mnemonics", "emoji": "🧠", "kind": "wiki", "mode": "mnemonic", "per": 1,
    "seeds": ["cranial nerves", "Glasgow Coma Scale", "Apgar score", "Virchow's triad", "rotator cuff", "inflammation signs",
              "FAST stroke", "medical mnemonic", "carpal bones", "brachial plexus"],
    "tags": "#medstudent #mnemonics #medicine #studytips"},
"symptom": {"label": "Know the signs", "emoji": "⚠️", "kind": "wiki", "per": 1,
    "seeds": ["heart attack", "stroke", "diabetes", "meningitis", "pre-eclampsia", "sepsis", "appendicitis", "asthma", "chronic kidney disease", "dehydration", "typhoid fever", "tuberculosis"],
    "parts": [("Signs and symptoms", ["signs and symptoms", "symptoms", "presentation", "clinical features", "signs"], 5),
              ("Causes and risk", ["causes", "risk factors"], 3), ("Diagnosis", ["diagnosis"], 2), ("Treatment", ["treatment", "management"], 2)],
    "tags": "#healthawareness #knowthesigns #medicine #health", "disclaimer": True},
"firstaid": {"label": "First aid", "emoji": "🩹", "kind": "wiki", "per": 1,
    "seeds": ["choking first aid", "seizure first aid", "burn first aid", "bleeding first aid", "fainting", "snakebite", "cardiopulmonary resuscitation", "nosebleed", "heat stroke", "drowning"],
    "parts": [("What to do", ["first aid", "treatment", "management", "emergency", "prevention"], 6)],
    "tags": "#firstaid #safety #health #medicine", "disclaimer": True},
"drug": {"label": "Drug of the day", "emoji": "💊", "kind": "wiki", "per": 1,
    "seeds": ["paracetamol", "ibuprofen", "amoxicillin", "metformin", "amlodipine", "salbutamol", "omeprazole", "aspirin", "oral rehydration therapy", "artemether", "ciprofloxacin", "diclofenac"],
    "parts": [("Uses", ["medical uses", "uses", "indications"], 3), ("Side effects", ["adverse effects", "side effects", "adverse reactions"], 3),
              ("Cautions", ["contraindications", "precautions", "warnings", "interactions"], 2), ("How it works", ["mechanism of action", "pharmacology"], 2)],
    "tags": "#pharmacology #medicine #health #drugs", "disclaimer": True},
"lab": {"label": "Test explained", "emoji": "🧪", "kind": "wiki", "per": 1,
    "seeds": ["complete blood count", "fasting blood sugar", "glycated hemoglobin", "lipid profile", "liver function tests", "serum creatinine", "electrocardiography", "blood pressure", "hemoglobin electrophoresis", "urinalysis"],
    "parts": [("Why it is done", ["medical use", "uses", "purpose", "indications", "clinical significance"], 3),
              ("How it is read", ["interpretation", "reference range", "results", "procedure", "classification"], 4), ("Limits", ["limitations", "risks"], 2)],
    "tags": "#labtests #medicine #health #diagnosis", "disclaimer": True},
"anatomy": {"label": "Anatomy and physiology", "emoji": "🫀", "kind": "wiki", "per": 1,
    "seeds": ["kidney", "heart", "lung", "liver", "pancreas", "small intestine", "human skin", "human brain", "red blood cell", "spleen", "thyroid"],
    "parts": [("Structure", ["structure", "anatomy", "gross anatomy", "overview"], 4), ("Function", ["function", "physiology"], 4),
              ("Clinical relevance", ["clinical significance", "clinical relevance", "disease", "disorders"], 3)],
    "tags": "#anatomy #physiology #medicine #didyouknow"},
"history": {"label": "Medical history", "emoji": "📜", "kind": "wiki", "per": 1,
    "seeds": ["history of vaccination", "discovery of penicillin", "history of insulin", "Ignaz Semmelweis", "stethoscope", "heart transplantation", "history of X-ray", "history of anesthesia", "eradication of smallpox", "polio eradication", "germ theory of disease"],
    "parts": [("The story", ["history", "discovery", "origins", "early history", "development"], 8)],
    "tags": "#medicalhistory #medicine #science #history"},
"case": {"label": "Case of the day", "emoji": "🩺", "kind": "case",
    "pmc": 'TITLE:"case report" AND OPEN_ACCESS:y', "tags": "#casestudy #medstudent #diagnosis #medicine"},
"forensic": {"label": "Forensic entomology", "emoji": "🔎", "kind": "wiki", "per": 2, "deep": "forensic",
    "seeds": ["forensic entomology", "blow fly", "post-mortem interval", "entomotoxicology", "insect colonisation of corpses", "carrion beetle", "maggot therapy", "decomposition insects"],
    "parts": [("How it works", ["methods", "procedure", "estimation", "development", "life cycle", "biology", "decomposition"], 4),
              ("Where it is used", ["applications", "uses", "forensic", "criminal", "legal", "case", "history"], 5)],
    "real": '("forensic entomology" OR "post-mortem interval" OR "blow fly") AND ("case report" OR "case study" OR casework)',
    "tags": "#forensicscience #entomology #forensics #science"},
"entomology": {"label": "Entomology and disease vectors", "emoji": "🦟", "kind": "wiki", "per": 2, "deep": "entomology",
    "seeds": ["medical entomology", "Anopheles", "tsetse fly", "triatominae kissing bug", "blackfly Simulium", "sandfly Phlebotominae", "myiasis", "body louse", "Aedes aegypti"],
    "parts": [("Why it matters", ["role in disease", "medical importance", "disease", "transmission", "health"], 4),
              ("Biology", ["life cycle", "biology", "description", "behaviour", "behavior"], 3), ("Control", ["control", "prevention", "management", "treatment"], 3)],
    "real": '("vector control" OR "insecticide resistance" OR "vector-borne") AND (field OR outbreak OR Africa)',
    "tags": "#entomology #insects #vectors #science"},
"parasite": {"label": "Parasitology", "emoji": "🪱", "kind": "wiki", "per": 2, "deep": "parasite",
    "seeds": ["parasitology", "schistosomiasis", "soil-transmitted helminthiasis", "Chagas disease", "onchocerciasis", "lymphatic filariasis", "leishmaniasis", "hookworm", "toxoplasmosis", "African trypanosomiasis", "malaria", "taeniasis", "dracunculiasis"],
    "parts": [("How it spreads", ["transmission", "life cycle", "cause", "causes", "pathophysiology"], 4), ("Signs and symptoms", ["signs and symptoms", "symptoms"], 4),
              ("Diagnosis and treatment", ["diagnosis", "treatment", "management"], 3), ("Prevention", ["prevention", "control"], 3),
              ("Who is affected", ["epidemiology", "distribution", "burden"], 3)],
    "real": '(parasitology OR helminth OR schistosomiasis OR Chagas OR leishmaniasis) AND (outbreak OR "field study" OR "case report" OR community)',
    "tags": "#parasitology #globalhealth #tropicalmedicine #medicine", "disclaimer": True},
}
_LATEST = {
"heart": ("Heart and circulation", "🫀", 'cardiology OR "heart failure" OR "myocardial infarction" OR "rheumatic heart disease" OR hypertension', ["cardiology new study heart", "heart disease new research"], "#cardiology #hearthealth #medicine"),
"brain": ("Brain and nerves", "🧠", 'neurology OR epilepsy OR "Alzheimer disease" OR stroke OR migraine', ["neurology new study brain", "Alzheimer OR Parkinson new research"], "#neurology #brainhealth #medicine"),
"cancer": ("Cancer", "🎗️", 'oncology OR "cancer screening" OR "cancer treatment" OR immunotherapy', ["cancer new research treatment", "cancer early detection new"], "#cancer #oncology #medicine"),
"diabetes": ("Diabetes and metabolism", "🩸", 'diabetes OR obesity OR "metabolic syndrome" OR insulin', ["diabetes new research treatment", "obesity new study"], "#diabetes #health #medicine"),
"mental": ("Mental health", "💭", 'psychiatry OR depression OR "anxiety disorder" OR "mental health"', ["mental health depression anxiety new study"], "#mentalhealth #psychiatry #medicine"),
"infection": ("Infection and vaccines", "🦠", '"infectious disease" OR vaccine OR "antimicrobial resistance" OR tuberculosis OR HIV', ["vaccine new study infectious disease", "antibiotic resistance new research"], "#infectiousdisease #vaccines #medicine"),
"surgery": ("Surgery and emergency", "🔪", 'surgery OR "emergency medicine" OR trauma OR anaesthesia', ["surgery new technique", "emergency medicine new guidelines"], "#surgery #emergencymedicine #medicine"),
"women_child": ("Women and children", "🤰", '"maternal health" OR paediatrics OR pediatrics OR pregnancy OR "sickle cell disease"', ["pregnancy maternal health new study", "children health new research"], "#womenshealth #pediatrics #medicine"),
"nutrition": ("Nutrition and lifestyle", "🥗", 'nutrition OR "dietary intervention" OR "physical activity" OR sleep', ["nutrition diet new study health", "sleep exercise new study health"], "#nutrition #healthylifestyle #medicine"),
"breakthrough": ("Breakthroughs", "🚀", '"randomized controlled trial" AND ("phase 3" OR "phase III")', ["medical breakthrough new treatment", "clinical trial results new drug"], "#medicalbreakthrough #medicine #science"),
"africa": ("Africa and Nigeria health", "🌍", '(Nigeria OR "sub-Saharan Africa") AND (health OR disease)', ["Nigeria health news medical", "Africa health research medicine"], "#africahealth #nigeria #medicine"),
}
for _k, (_l, _e, _p, _n, _t) in _LATEST.items():
    SECTIONS[_k] = {"label": _l, "emoji": _e, "kind": "latest", "pmc": _p, "news": _n, "tags": _t}

# ---------------- topic lists (the buttons) ----------------
def candidates(section, count=8):
    """Returns [{label, ref}]. Each source runs on its own, so one failure never empties the list."""
    errors.clear()
    s = SECTIONS[section]
    out = []
    if s["kind"] == "wiki":
        seeds = s["seeds"][:]
        random.shuffle(seeds)
        with ThreadPoolExecutor(max_workers=6) as ex:
            results = list(ex.map(lambda sd: safe("wikipedia:" + sd, wiki_search, sd, s.get("per", 1)), seeds[:8]))
        seen = set()
        for titles in results:
            for t in titles:
                if t not in seen:
                    seen.add(t)
                    out.append({"label": t, "ref": {"type": "wiki", "title": t}})
        random.shuffle(out)
    elif s["kind"] == "latest":
        with ThreadPoolExecutor(max_workers=4) as ex:
            f_p = ex.submit(safe, "europepmc", epmc, s["pmc"], 5, "P_PDATE_D desc", 30)
            f_n = [ex.submit(safe, "news", news, q, 2) for q in s["news"]]
            papers, newsl = f_p.result(), [f.result() for f in f_n]
        for p_ in papers:
            out.append({"label": "🔬 " + p_["title"], "ref": {"type": "paper", **p_}})
        for lst in newsl:
            for n in lst:
                out.append({"label": "📰 " + n["title"], "ref": {"type": "news", **n}})
        random.shuffle(out)
    elif s["kind"] == "case":
        today = datetime.date.today()
        q = s["pmc"] + f" AND FIRST_PDATE:[{today - datetime.timedelta(days=365)} TO {today}]"
        for p_ in safe("europepmc", epmc, q, 25):
            if "year-old" in p_["abstract"][:140] or re.match(r"(?i)\W*(a|an|the)?\s*\d+", p_["abstract"]):
                out.append({"label": "Case: " + clean(p_["abstract"], 48), "ref": {"type": "case", **p_}})
        random.shuffle(out)
    return out[:count]

# ---------------- full post builder ----------------
def _wrap(s, title, body, links, extra_tail=""):
    disc = "\n\nGeneral information, not medical advice." if s.get("disclaimer") else ""
    txt = f"{s['emoji']} {title}\n\n{body}{extra_tail}{disc}\n\n{s['tags']}"
    return txt[:3600], links

def _real_world(s, title):
    if not s.get("real"):
        return "", None
    try:
        hits = epmc(f'({s["real"]}) AND ("{title}" OR {title.split()[0]})', 1, sort="CITED desc")
        if not hits:
            hits = epmc(s["real"], 1, sort="P_PDATE_D desc")
        if hits:
            h = hits[0]
            return (f"\n\n📌 Real-world example (published research):\n{h['title']}\n{first_sents(h['abstract'], 3, 520)}", h["link"])
    except Exception as e:
        logging.warning("real-world fetch failed: %s", e)
    return "", None

def build_post(section, ref):
    """Returns (post_text, [source links]) or raises."""
    s = SECTIONS[section]
    t = ref["type"]
    if t == "paper":
        body = f"{first_sents(ref['abstract'], 4, 800)}\n\nPublished in: {ref['meta']}"
        return _wrap(s, ref["title"], body, [ref["link"]])
    if t == "news":
        body = "This is a developing story. Open the source for the full details, then add your own take."
        return _wrap(s, ref["title"], body + f"\n\nReported by: {ref['meta']}", [ref["link"]])
    if t == "case":
        body = f"{first_sents(ref['abstract'], 3, 520)}\n\nWhat's your diagnosis? Comment below 👇"
        return _wrap(s, "Case of the day", body, [ref["link"]]), ref["title"]
    a = wiki_article(ref["title"])
    secs, links = a["secs"], [a["url"]]
    intro = first_sents(a["intro"], 3)
    if s.get("mode") == "mnemonic":
        hits = []
        for txt in [a["intro"]] + list(a["secs"].values()):
            hits += [x for x in sentences(txt) if re.search(r"(?i)mnemonic|stands for|to remember", x)]
        body = "\n\n".join(hits[:4]) or f"No mnemonic is written in the source for this one. Key facts:\n\n{intro}"
        return _wrap(s, a["title"], body, links)
    if s.get("mode") == "myth":
        txt = find_section(secs, ["myth", "misconception"])
        hits = sentences(txt)[:6] if txt else []
        if not hits:
            for tx in [a["intro"]] + list(secs.values()):
                hits += [x for x in sentences(tx) if re.search(r"(?i)myth|misconception|contrary to popular|commonly believed|incorrectly", x)]
        body = "\n\n".join(hits[:5]) or f"No myth section was found in this source. Background:\n\n{intro}"
        return _wrap(s, a["title"], body, links)
    blocks = [intro] if intro else []
    for label, keys, n in s.get("parts", []):
        txt = find_section(secs, keys)
        if txt:
            blocks.append(f"{label}:\n{first_sents(txt, n)}")
    body = "\n\n".join(blocks) or intro or "The source has no usable text on this topic."
    tail = ""
    if s.get("real"):
        tail, rl = _real_world(s, a["title"])
        if rl:
            links.append(rl)
    return _wrap(s, a["title"], body, links, tail)

# ---------------- /info ----------------
def lookup(q):
    out = []
    try:
        hits = wiki_search(q, 1)
        if hits:
            a = wiki_article(hits[0])
            out.append(f"<b>{html.escape(a['title'])}</b>\n{html.escape(first_sents(a['intro'], 4, 800))}\n{a['url']}")
    except Exception as e:
        logging.warning("lookup wiki %s", e)
    try:
        for x in epmc(q, 3):
            out.append(f"🔬 {html.escape(x['title'])}\n{html.escape(x['meta'])}\n{x['link']}")
    except Exception as e:
        logging.warning("lookup epmc %s", e)
    return "\n\n".join(out) or "Couldn't find anything on that right now. Try another word."


def selftest():
    import time as _t
    checks = [
        ("Wikipedia search", lambda: wiki_search("kidney", 1)),
        ("Wikipedia article", lambda: wiki_article("Kidney")["intro"][:50]),
        ("Europe PMC", lambda: epmc("malaria", 1)),
        ("Google News", lambda: news("health", 1)),
    ]
    lines = []
    for name, fn in checks:
        t0 = _t.time()
        try:
            res = fn()
            ok = "OK" if res else "EMPTY (reached the site but got nothing)"
        except Exception as e:
            ok = "FAILED: " + why(e)
        lines.append(f"{name}: {ok} ({_t.time() - t0:.1f}s)")
    return "\n".join(lines)
