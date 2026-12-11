"""Live content engine: pulls posts on its own from real sources. No pre-written content.
Sources: Europe PMC (research papers, new and classic), Wikipedia (explainers),
Google News RSS (news). Every post carries its source link."""
import json, re, time, html, random, hashlib, datetime, logging
from urllib.parse import quote
import requests, feedparser

UA = {"User-Agent": "MedContentBot/1.0 (personal study project)"}
SEEN_FILE = "content_seen.json"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKI_SUM = "https://en.wikipedia.org/api/rest_v1/page/summary/"

# Edit freely: add topics, seeds and queries. Nothing here is a finished post, only where to look.
TOPICS = {
"forensic": {"label": "🔎 Forensic entomology",
    "wiki": ["forensic entomology", "blowfly maggots decomposition", "post-mortem interval insects", "entomotoxicology",
             "insect succession on carrion", "Calliphoridae", "maggot therapy"],
    "pmc": '"forensic entomology" OR entomotoxicology OR "post-mortem interval" OR "blow fly" OR "carrion insects"',
    "news": ["forensic entomology", "insects crime scene time of death"],
    "tags": "#forensicscience #entomology #forensics #science"},
"entomology": {"label": "🦟 Entomology",
    "wiki": ["medical entomology", "mosquito disease vector", "tsetse fly", "kissing bug", "blackfly river blindness",
             "sandfly", "myiasis", "lice typhus", "flea plague"],
    "pmc": '"medical entomology" OR "vector control" OR mosquito OR tsetse OR triatomine OR "insecticide resistance"',
    "news": ["entomology new study insects", "mosquito vector control new research"],
    "tags": "#entomology #insects #vectors #science"},
"parasite": {"label": "🪱 Parasitology",
    "wiki": ["parasitology", "schistosomiasis", "soil-transmitted helminthiasis", "Chagas disease", "onchocerciasis",
             "lymphatic filariasis", "leishmaniasis", "hookworm", "toxoplasmosis", "African trypanosomiasis", "malaria", "neglected tropical diseases"],
    "pmc": 'parasitology OR "neglected tropical disease" OR helminth OR schistosomiasis OR Plasmodium OR Trypanosoma OR Leishmania',
    "news": ["parasitology new research", "neglected tropical disease new study", "malaria new study vaccine"],
    "tags": "#parasitology #globalhealth #tropicalmedicine #medicine"},
"heart": {"label": "🫀 Heart and circulation",
    "wiki": ["myocardial infarction", "rheumatic heart disease", "heart failure", "atrial fibrillation", "hypertension", "cardiomyopathy", "stroke"],
    "pmc": 'cardiology OR "heart failure" OR "myocardial infarction" OR "rheumatic heart disease" OR hypertension',
    "news": ["cardiology new study heart", "heart disease new research"],
    "tags": "#cardiology #hearthealth #medicine #medicalnews"},
"brain": {"label": "🧠 Brain and nerves",
    "wiki": ["epilepsy", "Alzheimer's disease", "Parkinson's disease", "migraine", "meningitis", "multiple sclerosis"],
    "pmc": 'neurology OR epilepsy OR "Alzheimer disease" OR stroke OR migraine',
    "news": ["neurology new study brain", "Alzheimer OR Parkinson new research"],
    "tags": "#neurology #brainhealth #medicine #medicalnews"},
"cancer": {"label": "🎗️ Cancer",
    "wiki": ["cancer screening", "breast cancer", "cervical cancer", "prostate cancer", "immunotherapy", "leukemia"],
    "pmc": 'oncology OR "cancer screening" OR "cancer treatment" OR immunotherapy',
    "news": ["cancer new research treatment", "cancer early detection new"],
    "tags": "#cancer #oncology #medicine #medicalnews"},
"diabetes": {"label": "🩸 Diabetes and metabolism",
    "wiki": ["type 2 diabetes", "type 1 diabetes", "diabetic ketoacidosis", "obesity", "metabolic syndrome", "insulin"],
    "pmc": 'diabetes OR obesity OR "metabolic syndrome" OR insulin',
    "news": ["diabetes new research treatment", "obesity new study"],
    "tags": "#diabetes #health #medicine #endocrinology"},
"mental": {"label": "💭 Mental health",
    "wiki": ["depression (mood)", "anxiety disorder", "schizophrenia", "bipolar disorder", "PTSD", "suicide prevention"],
    "pmc": 'psychiatry OR depression OR "anxiety disorder" OR "mental health"',
    "news": ["mental health depression anxiety new study"],
    "tags": "#mentalhealth #psychiatry #health #medicine"},
"infection": {"label": "🦠 Infection and vaccines",
    "wiki": ["tuberculosis", "HIV/AIDS", "vaccine", "antimicrobial resistance", "Lassa fever", "cholera", "typhoid fever", "hepatitis B"],
    "pmc": '"infectious disease" OR vaccine OR "antimicrobial resistance" OR tuberculosis OR HIV',
    "news": ["vaccine new study infectious disease", "antibiotic resistance new research"],
    "tags": "#infectiousdisease #vaccines #globalhealth #medicine"},
"surgery": {"label": "🔪 Surgery and emergency",
    "wiki": ["appendicitis", "trauma surgery", "anesthesia", "cardiopulmonary resuscitation", "sepsis", "burn"],
    "pmc": 'surgery OR "emergency medicine" OR "trauma" OR anaesthesia',
    "news": ["surgery new technique", "emergency medicine new guidelines"],
    "tags": "#surgery #emergencymedicine #medicine #medstudent"},
"women_child": {"label": "🤰 Women and children",
    "wiki": ["pre-eclampsia", "postpartum haemorrhage", "sickle cell disease", "neonatal sepsis", "malnutrition", "oral rehydration therapy"],
    "pmc": '"maternal health" OR paediatrics OR pediatrics OR pregnancy OR "sickle cell disease"',
    "news": ["pregnancy maternal health new study", "children health new research"],
    "tags": "#womenshealth #pediatrics #maternalhealth #medicine"},
"nutrition": {"label": "🥗 Nutrition and lifestyle",
    "wiki": ["nutrition", "vitamin D deficiency", "anemia", "sleep", "physical activity"],
    "pmc": 'nutrition OR "dietary intervention" OR "physical activity" OR sleep',
    "news": ["nutrition diet new study health", "sleep exercise new study health"],
    "tags": "#nutrition #healthylifestyle #health #medicine"},
"breakthrough": {"label": "🚀 Breakthroughs",
    "wiki": ["clinical trial", "gene therapy", "CAR T-cell therapy", "mRNA vaccine", "CRISPR", "telemedicine"],
    "pmc": '"randomized controlled trial" AND ("phase 3" OR "phase III")',
    "news": ["medical breakthrough new treatment", "clinical trial results new drug", "artificial intelligence medicine diagnosis new"],
    "tags": "#medicalbreakthrough #medicine #health #science"},
"africa": {"label": "🌍 Africa and Nigeria health",
    "wiki": ["Lassa fever", "health in Nigeria", "sickle cell disease", "Ebola", "malaria", "river blindness"],
    "pmc": '(Nigeria OR "sub-Saharan Africa") AND (health OR disease)',
    "news": ["Nigeria health news medical", "Africa health research medicine"],
    "tags": "#africahealth #nigeria #medicine #health"},
}
KINDS = ["wiki", "paper", "news", "classic"]
KIND_LABEL = {"wiki": "🧠 Explainer", "paper": "🔬 New research", "news": "📰 News", "classic": "📚 Classic paper"}
errors = []

def _get(url, params=None, timeout=15):
    r = requests.get(url, params=params, headers=UA, timeout=timeout)
    r.raise_for_status()
    return r

def clean(t, n=None):
    t = html.unescape(re.sub(r"<[^>]+>", " ", t or ""))
    t = re.sub(r"\s+", " ", t).strip()
    if n and len(t) > n:
        t = t[:n].rsplit(" ", 1)[0] + "..."
    return t

def sentences(t):
    return [s for s in re.split(r"(?<=[.!?])\s+", t) if len(s) > 20]

def first_sents(t, n=3, limit=420):
    out, size = [], 0
    for s in sentences(t)[:n]:
        if size + len(s) > limit and out:
            break
        out.append(s)
        size += len(s)
    return " ".join(out)

def uid_of(*parts):
    return hashlib.md5("|".join(parts).encode()).hexdigest()

def load_seen():
    try:
        return set(json.load(open(SEEN_FILE)))
    except Exception:
        return set()

seen = load_seen()

def save_seen():
    try:
        json.dump(list(seen)[-6000:], open(SEEN_FILE, "w"))
    except Exception:
        pass

# ---------------- fetchers ----------------
def fetch_news(topic):
    t, items = TOPICS[topic], []
    for q in t["news"]:
        feed = feedparser.parse(_get("https://news.google.com/rss/search?q=" + quote(q + " when:3d") + "&hl=en&gl=NG&ceid=NG:en").content)
        for e in feed.entries[:15]:
            d = e.get("published_parsed")
            link, title = e.get("link", ""), clean(e.get("title", ""))
            if not link or not d or (time.time() - time.mktime(d)) / 86400 > 3:
                continue
            src = (e.get("source") or {}).get("title", "")
            items.append({"kind": "news", "topic": topic, "title": title, "link": link, "text": "", "meta": src,
                          "uid": uid_of(link)})
    random.shuffle(items)
    return items

def fetch_papers(topic, classic=False):
    t = TOPICS[topic]
    q = f"({t['pmc']}) AND HAS_ABSTRACT:Y"
    if not classic:
        today = datetime.date.today()
        q += f" AND (FIRST_PDATE:[{today - datetime.timedelta(days=45)} TO {today}])"
    params = {"query": q, "format": "json", "resultType": "core", "pageSize": 40 if classic else 25,
              "sort": "CITED desc" if classic else "P_PDATE_D desc"}
    res = _get(EPMC, params).json().get("resultList", {}).get("result", [])
    items = []
    for x in res:
        title, abstract = clean(x.get("title", "")), clean(x.get("abstractText", ""), 1200)
        if not title or len(abstract) < 150:
            continue
        link = f"https://doi.org/{x['doi']}" if x.get("doi") else (
            f"https://pubmed.ncbi.nlm.nih.gov/{x['pmid']}/" if x.get("pmid") else "")
        if not link:
            continue
        meta = f"{x.get('journalTitle', '')} ({x.get('pubYear', '')})".strip()
        items.append({"kind": "classic" if classic else "paper", "topic": topic, "title": title, "link": link,
                      "text": abstract, "meta": meta, "uid": uid_of(link)})
    random.shuffle(items)
    return items

def fetch_wiki(topic):
    t, items = TOPICS[topic], []
    seeds = t["wiki"][:]
    random.shuffle(seeds)
    for seed in seeds[:3]:
        r = _get(WIKI_API, {"action": "query", "list": "search", "srsearch": seed, "format": "json", "srlimit": 6}).json()
        for hit in r.get("query", {}).get("search", []):
            title = hit["title"]
            try:
                j = _get(WIKI_SUM + quote(title.replace(" ", "_"), safe="")).json()
            except Exception:
                continue
            ext = clean(j.get("extract", ""))
            if j.get("type") == "disambiguation" or len(ext) < 120:
                continue
            link = (j.get("content_urls", {}).get("desktop", {}) or {}).get("page", "")
            if link:
                items.append({"kind": "wiki", "topic": topic, "title": j.get("title", title), "link": link,
                              "text": ext, "meta": "Wikipedia", "uid": uid_of(link)})
    random.shuffle(items)
    return items

def fetch(topic, kind):
    if kind == "news":
        return fetch_news(topic)
    if kind == "paper":
        return fetch_papers(topic)
    if kind == "classic":
        return fetch_papers(topic, classic=True)
    return fetch_wiki(topic)

# ---------------- pack builder ----------------
def build_pack(total, only=None):
    errors.clear()
    topics = [only] if only else list(TOPICS)
    random.shuffle(topics)
    if not only:
        for must in ("parasite", "entomology", "forensic"):   # always get a slot
            topics.remove(must)
            topics.insert(0, must)
    cache, out, i = {}, [], 0

    def take(topic, kind):
        if (topic, kind) not in cache:
            try:
                cache[(topic, kind)] = fetch(topic, kind)
            except Exception as e:
                errors.append(f"{kind}:{topic}")
                logging.warning("fetch %s %s failed: %s", topic, kind, e)
                cache[(topic, kind)] = []
        pool = cache[(topic, kind)]
        while pool:
            it = pool.pop(0)
            if it["uid"] not in seen:
                return it
        return None

    while len(out) < total and i < total * 6:
        topic = topics[i % len(topics)]
        i += 1
        start = random.randrange(len(KINDS))
        for k in range(len(KINDS)):
            it = take(topic, KINDS[(start + k) % len(KINDS)])
            if it:
                seen.add(it["uid"])
                out.append(it)
                break
    save_seen()
    return out

# ---------------- formatting ----------------
def format_item(it):
    t = TOPICS[it["topic"]]
    kind, title, link, text, meta = it["kind"], it["title"], it["link"], it["text"], it["meta"]
    tags = t["tags"]
    label = f"{KIND_LABEL[kind]} · {t['label']}"
    if kind == "news":
        cap = f"🚨 {title}\n\nWhat do you think? 👇\n\nSource: {link}" + (f" ({meta})" if meta else "") + f"\n\n{tags}"
        script = (f"HOOK (0-3s): {title}\nPOINT 1 (3-15s): Open the source and pull out the main finding in one sentence.\n"
                  f"POINT 2 (15-28s): Say why it matters to ordinary people.\nCTA (28-35s): Follow for daily medical updates.")
    else:
        body = first_sents(text, 3)
        head = {"wiki": "💡", "paper": "🔬 New research:", "classic": "📚 Classic paper:"}[kind]
        extra = f"\n\nPublished in: {meta}" if kind != "wiki" else ""
        cap = f"{head} {title}\n\n{body}{extra}\nSource: {link}\n\n{tags}"
        ss = sentences(text)
        p1 = ss[0] if ss else title
        p2 = ss[1] if len(ss) > 1 else "Read the full source for the details."
        script = (f"HOOK (0-3s): {title}\nPOINT 1 (3-15s): {p1}\nPOINT 2 (15-28s): {p2}\n"
                  f"CTA (28-35s): Follow for daily medical info.")
    yt = "https://www.youtube.com/results?search_query=" + quote(title[:90])
    return label, cap, script, yt

# ---------------- /info ----------------
def lookup(q):
    out = []
    try:
        r = _get(WIKI_API, {"action": "query", "list": "search", "srsearch": q, "format": "json", "srlimit": 1}).json()
        hits = r.get("query", {}).get("search", [])
        if hits:
            j = _get(WIKI_SUM + quote(hits[0]["title"].replace(" ", "_"), safe="")).json()
            link = (j.get("content_urls", {}).get("desktop", {}) or {}).get("page", "")
            out.append(f"<b>{html.escape(j.get('title', ''))}</b>\n{html.escape(first_sents(clean(j.get('extract', '')), 4, 700))}\n{link}")
    except Exception as e:
        logging.warning("lookup wiki %s", e)
    try:
        res = _get(EPMC, {"query": f"({q}) AND HAS_ABSTRACT:Y", "format": "json", "resultType": "core",
                          "pageSize": 3, "sort": "P_PDATE_D desc"}).json().get("resultList", {}).get("result", [])
        for x in res:
            link = f"https://doi.org/{x['doi']}" if x.get("doi") else f"https://pubmed.ncbi.nlm.nih.gov/{x.get('pmid', '')}/"
            out.append(f"🔬 {html.escape(clean(x.get('title', '')))}\n{html.escape(x.get('journalTitle', ''))} ({x.get('pubYear', '')})\n{link}")
    except Exception as e:
        logging.warning("lookup epmc %s", e)
    return "\n\n".join(out) or "Couldn't find anything on that right now. Try another word."
