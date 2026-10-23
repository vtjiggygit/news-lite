"""Extras for the home page and articles (all built from data the server already has or from free, keyless
sources, and all fetched in the background, never while a page waits):

- trending searches from Google Trends' daily RSS (Washington State first, then the US), each with how many
  News Lite stories match it and Google's own news links for it;
- the topics most outlets are covering: names and phrases in many outlets' current headlines;
- "Also covering this story": the same story at other outlets, by shared headline words;
- Seattle's weather (Open-Meteo) and the US markets (Yahoo Finance's chart API).
"""

import collections
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from lite.core import Fetcher, match_score, plain_text, search_words

TRENDS_URL = "https://trends.google.com/trending/rss?geo={geo}"
TREND_GEOS = [("US-WA", "Washington"), ("US", "US")]
HT = {"ht": "https://trends.google.com/trending/rss"}
TRENDS_SHOWN = 10
TOPICS_SHOWN = 10
TOPIC_MIN_OUTLETS = 3
TOPIC_HOURS = 36
DESKTOP = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/124.0 Safari/537.36"}

# Capitalised words that start headlines or label them rather than name a topic.
NOT_TOPICS = set("""a an the and or but if of in on at to for from by with without about after before over under
into as is are was were be been being it its this that these those he she they we you i my our your their his her
how why what when where who which whose here there now new news live watch video videos photo photos opinion
analysis review reviews exclusive breaking update updates report reports says said week weeks today tonight
tomorrow yesterday year years day days best first top more most still just than then not no yes all every some
one two three four five six seven eight nine ten can could will would should may might must do does did don't
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august
september october november december jan feb mar apr jun jul aug sep sept oct nov dec mr mrs ms dr st
deal deals sale how-to guide guides podcast quiz look inside meet see get gets got make makes made take takes
""".split())
# Single nationality words ("American", "Chinese") describe stories rather than name a topic.
DEMONYM = re.compile(r"[a-z]+(?:ican|ian|ese|ish|ean)s?")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9.&'’-]*")


# --------------------------------------------------------------------------- Google Trends

def traffic_number(text):
    """ "10K+" / "10000+" -> 10000."""
    m = re.match(r"([\d,.]+)\s*([KkMm]?)", text or "")
    if not m:
        return 0
    n = float(m.group(1).replace(",", ""))
    return int(n * {"k": 1_000, "m": 1_000_000}.get(m.group(2).lower(), 1))


def google_trends(fetcher, geo):
    """[{"term", "traffic", "news": [{"title", "url", "source"}]}] for one region, most searched first."""
    xml = fetcher.get(TRENDS_URL.format(geo=geo), accept="application/rss+xml, */*")[1]
    trends = []
    for item in ET.fromstring(xml.encode("utf-8")).iter("item"):
        term = plain_text(item.findtext("title"))
        if not term:
            continue
        news = [{"title": plain_text(n.findtext("ht:news_item_title", namespaces=HT)),
                 "url": (n.findtext("ht:news_item_url", namespaces=HT) or "").strip(),
                 "source": plain_text(n.findtext("ht:news_item_source", namespaces=HT))}
                for n in item.findall("ht:news_item", HT)]
        trends.append({"term": term, "traffic": traffic_number(item.findtext("ht:approx_traffic", namespaces=HT)),
                       "news": [n for n in news if n["url"].startswith("https://") and n["title"]]})
    return sorted(trends, key=lambda t: -t["traffic"])


def display_case(term, texts):
    """Google lowercases its trends ("lebron james"); use the casing the term has in a headline, if any."""
    pattern = re.compile(r"\b" + re.escape(term) + r"\b", re.I)
    for text in texts:
        m = pattern.search(text or "")
        if m and m.group(0) != m.group(0).lower():
            return m.group(0)
    return " ".join(w if len(w) <= 3 and w.isalpha() and w in ("vs",) else w[:1].upper() + w[1:] for w in term.split())


def story_pool(fronts):
    """[(site, story)] from every loaded front page, each link once."""
    seen, pool = set(), []
    for site, front in fronts:
        for _, stories in front.get("sections") or []:
            for st in stories:
                if st["link"] not in seen:
                    seen.add(st["link"])
                    pool.append((site, st))
    return pool


def trending_searches(trends_by_geo, fronts):
    """The searches to show: Washington's trends first, then the US's, each term once, with how many stories
    on News Lite's front pages match it (as the search would find them)."""
    pool = story_pool(fronts)
    titles = [st["title"] for _, st in pool]
    shown, seen = [], set()
    for geo, label in TREND_GEOS:
        for trend in trends_by_geo.get(geo) or []:
            key = " ".join(search_words(trend["term"]))
            if not key or any(f" {key} " in f" {k} " or f" {k} " in f" {key} " for k in seen):
                continue  # "76ers" after "Philadelphia 76ers", or the reverse
            seen.add(key)
            words = search_words(trend["term"])
            count = sum(1 for _, st in pool if match_score(st, words))
            texts = titles + [n["title"] for n in trend["news"]]
            shown.append({"term": display_case(trend["term"], texts), "query": trend["term"], "traffic": trend["traffic"],
                          "region": label, "count": count, "news": trend["news"]})
    # Terms News Lite has stories on first (most searched first within each group), then the rest.
    with_stories = [t for t in shown if t["count"]]
    without = [t for t in shown if not t["count"]]
    return (with_stories + without)[:TRENDS_SHOWN]


# --------------------------------------------------------------------------- what most outlets are covering

def _title_cased(title):
    words = [w for w in WORD.findall(title) if w.lower() not in NOT_TOPICS]
    return len(words) >= 4 and sum(1 for w in words if w[0].isupper()) >= 0.7 * len(words)


def _clean(word):
    return re.sub(r"(?:['’]s|['’])$", "", word.strip(".-’'"))


def _tokens(title):
    """[(word, starts a clause)]: the first word and words after ":", "—" or "|" are capitalised anyway."""
    out, start = [], True
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9.&'’-]*|[:—|?!]", title):
        tok = m.group(0)
        if tok in ":—|?!":
            start = True
            continue
        out.append((_clean(tok), start))
        start = False
    return out


def _name_words(titles):
    """Lowercased words that are names: capitalised in most of their mid-headline uses (so "world" or "home",
    usually lowercase, don't count, but "Meta" or "Seahawks" do)."""
    capital, lower = collections.Counter(), collections.Counter()
    for title in titles:
        for word, start in _tokens(title):
            if start or len(word) < 2:
                continue
            (capital if word[0].isupper() else lower)[word.lower()] += 1
    return {w for w, n in capital.items() if w not in NOT_TOPICS and n >= 0.7 * (n + lower[w])}


def _candidates(title, names):
    """Runs of name words in a sentence-case headline, and their 1-3 word sub-phrases."""
    runs, run = [], []
    for word, _ in _tokens(title):
        if word[:1].isupper() and word.lower() in names:
            run.append(word)
        else:
            if run:
                runs.append(run)
            run = []
    if run:
        runs.append(run)
    phrases = set()
    for run in runs:
        for n in (1, 2, 3):
            for i in range(len(run) - n + 1):
                phrases.add(" ".join(run[i:i + n]))
    return phrases


def covered_topics(fronts, outlet_names=()):
    """[(phrase, number of outlets)]: names and phrases in the headlines of at least TOPIC_MIN_OUTLETS
    outlets (stories from the last TOPIC_HOURS hours, or undated ones on a front page now)."""
    since = datetime.now(timezone.utc) - timedelta(hours=TOPIC_HOURS)
    pool = [(site, st) for site, st in story_pool(fronts) if not st.get("published") or st["published"] >= since]
    unwanted = {" ".join(re.findall(r"[a-z0-9]+", n.lower())) for n in outlet_names}
    sentence_case = [st["title"] for _, st in pool if not _title_cased(st["title"])]
    names = _name_words(sentence_case)
    candidates = set()
    for title in sentence_case:
        candidates |= _candidates(title, names)
    lowered = [(site.slug, " " + " ".join(re.findall(r"[a-z0-9]+", _clean_title(st["title"]))) + " ") for site, st in pool]
    counts = {}
    for phrase in candidates:
        key = " ".join(re.findall(r"[a-z0-9]+", phrase.lower()))
        if key in unwanted or len(key) < 3 or DEMONYM.fullmatch(key):
            continue
        outlets = {slug for slug, text in lowered if f" {key} " in text}
        if len(outlets) >= TOPIC_MIN_OUTLETS:
            counts[phrase] = len(outlets)
    # Prefer the fuller name ("Vivek Ramaswamy" over "Ramaswamy") when it covers nearly as many outlets.
    kept = []
    for phrase, n in sorted(counts.items(), key=lambda kv: (-len(kv[0].split()), -kv[1])):
        low = phrase.lower()
        if any(re.search(r"" + re.escape(low) + r"", k.lower()) and m >= 0.6 * n for k, m in kept):
            continue
        kept.append((phrase, n))
    return sorted(kept, key=lambda kv: -kv[1])[:TOPICS_SHOWN]


def _clean_title(title):
    return re.sub(r"['’]s\b", "", title.lower())


# --------------------------------------------------------------------------- the same story elsewhere

STORY_STOP = NOT_TOPICS | {"amid", "against", "despite", "via", "per", "up", "down", "out", "off", "back", "his",
                           "her", "over", "near", "says", "say", "told", "set", "could", "would", "has", "have", "had"}


def story_words(title):
    return {w for w in re.findall(r"[a-z0-9]+", _clean_title(title)) if len(w) > 2 and w not in STORY_STOP}


def same_story(title, fronts, own_slug, limit=5):
    """[(site, story)] at other outlets whose headlines share enough distinctive words with `title`."""
    mine = story_words(title)
    if len(mine) < 3:
        return []
    best = {}
    for site, st in story_pool(fronts):
        if site.slug == own_slug:
            continue
        theirs = story_words(st["title"])
        shared = mine & theirs
        if len(shared) >= 3 and len(shared) >= 0.4 * min(len(mine), len(theirs)):
            score = len(shared) / len(mine | theirs)
            if site.slug not in best or best[site.slug][0] < score:
                best[site.slug] = (score, site, st)
    ranked = sorted(best.values(), key=lambda item: -item[0])
    return [(site, st) for _, site, st in ranked[:limit]]


# --------------------------------------------------------------------------- weather and markets

WEATHER_URL = ("https://api.open-meteo.com/v1/forecast?latitude=47.61&longitude=-122.33"
               "&current=temperature_2m,weather_code&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
               "&temperature_unit=fahrenheit&timezone=America%2FLos_Angeles&forecast_days=1")
# WMO weather codes -> (icon, words)
WEATHER = [((0,), "☀️", "Clear"), ((1, 2), "⛅", "Partly cloudy"), ((3,), "☁️", "Cloudy"), ((45, 48), "🌫️", "Fog"),
           ((51, 53, 55, 56, 57), "🌦️", "Drizzle"), ((61, 63, 65, 66, 67, 80, 81, 82), "🌧️", "Rain"),
           ((71, 73, 75, 77, 85, 86), "🌨️", "Snow"), ((95, 96, 99), "⛈️", "Thunderstorms")]
INDICES = [("^GSPC", "S&P 500"), ("^DJI", "Dow"), ("^IXIC", "Nasdaq")]


def seattle_weather(fetcher):
    data = fetcher.json(WEATHER_URL)
    code = (data.get("current") or {}).get("weather_code")
    icon, words = next(((i, w) for codes, i, w in WEATHER if code in codes), ("🌡️", ""))
    daily = data.get("daily") or {}
    first = lambda key: (daily.get(key) or [None])[0]
    return {"temp": round((data.get("current") or {}).get("temperature_2m")), "icon": icon, "words": words,
            "high": first("temperature_2m_max"), "low": first("temperature_2m_min"),
            "rain": first("precipitation_probability_max")}


def markets(fetcher):
    """[{"name", "price", "pct"}] for the three US indices (the day's move against the previous close)."""
    out = []
    for symbol, name in INDICES:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol.replace('^', '%5E')}?range=1d&interval=5m"
        data = json.loads(fetcher.get(url, accept="application/json", headers=DESKTOP)[1])
        meta = (((data.get("chart") or {}).get("result") or [{}])[0] or {}).get("meta") or {}
        price, prev = meta.get("regularMarketPrice"), meta.get("chartPreviousClose") or meta.get("previousClose")
        if price and prev:
            out.append({"name": name, "price": price, "pct": (price / prev - 1) * 100})
    return out
