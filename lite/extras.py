"""Extras for the home page and articles (all built from data the server already has or from free, keyless
sources, and all fetched in the background, never while a page waits):

- trending searches from Google Trends' daily RSS (Washington State first, then the US), each with how many
  News Lite stories match it and Google's own news links for it;
- "Also covering this story": the same story at other outlets, by shared headline words;
- Seattle's weather (Open-Meteo) and the US markets (Yahoo Finance's chart API).
"""

import json
import re
import xml.etree.ElementTree as ET

from lite.core import Fetcher, match_score, plain_text, search_words

TRENDS_URL = "https://trends.google.com/trending/rss?geo={geo}"
TREND_GEOS = [("US-WA", "Washington"), ("US", "US")]
HT = {"ht": "https://trends.google.com/trending/rss"}
TRENDS_SHOWN = 10
DESKTOP = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/124.0 Safari/537.36"}

# Words too common to say two headlines are about the same story.
COMMON = set("""a an the and or but if of in on at to for from by with without about after before over under
into as is are was were be been being it its this that these those he she they we you i my our your their his her
how why what when where who which whose here there now new news live watch video videos photo photos opinion
analysis review reviews exclusive breaking update updates report reports says said week weeks today tonight
tomorrow yesterday year years day days best first top more most still just than then not no yes all every some
one two three four five six seven eight nine ten can could will would should may might must do does did don't
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august
september october november december jan feb mar apr jun jul aug sep sept oct nov dec mr mrs ms dr st
deal deals sale how-to guide guides podcast quiz look inside meet see get gets got make makes made take takes
""".split())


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


def _clean_title(title):
    return re.sub(r"['’]s\b", "", title.lower())


# --------------------------------------------------------------------------- the same story elsewhere

STORY_STOP = COMMON | {"amid", "against", "despite", "via", "per", "up", "down", "out", "off", "back", "his",
                           "her", "over", "near", "says", "say", "told", "set", "could", "would", "has", "have", "had",
                       # numbers say nothing about which story it is
                       "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}


def story_words(title):
    return {w for w in re.findall(r"[a-z0-9]+", _clean_title(title)) if len(w) > 2 and w not in STORY_STOP}


def title_words(title):
    """(the headline's telling words in order, those of them that are names). A capital says nothing about the first
    word, or in a headline that capitalises every word."""
    known = story_words(title)
    words = [w for w in re.findall(r"[^\W_]+", re.sub(r"['’]s\b", "", title)) if w.lower() in known and not w.isdigit()]
    words = list(dict.fromkeys(words))
    return words, [w for w in words[1:] if w[0].isupper()] if any(w.islower() for w in words) else []


def story_search(title, limit=3):
    """A search for the same story elsewhere: the headline's first telling word and its names ("Shooting California
    gurdwara" from "Shooting at California gurdwara, 7 injured, one suspect held")."""
    words, names = title_words(title)
    picked = (words[:1] + names[:limit - 1] + [w for w in words[1:] if w not in names])[:limit]
    return " ".join(w for w in words if w in picked)


def same_story(title, fronts, own_slug, limit=5):
    """[(site, story)] at other outlets whose headlines share enough distinctive words with `title`: three that
    include one of its names, or four. (Two different shootings share "shooting", "suspect" and "injured".)"""
    mine = story_words(title)
    if len(mine) < 3:
        return []
    names = {w.lower() for w in title_words(title)[1]}
    best = {}
    for site, st in story_pool(fronts):
        if site.slug == own_slug:
            continue
        theirs = story_words(st["title"])
        shared = mine & theirs
        if (len(shared) >= 3 and (len(shared) >= 4 or not names or shared & names)
                and len(shared) >= 0.4 * min(len(mine), len(theirs))):
            score = len(shared) / len(mine | theirs)
            if site.slug not in best or best[site.slug][0] < score:
                best[site.slug] = (score, site, st)
    ranked = sorted(best.values(), key=lambda item: -item[0])
    return [(site, st) for _, site, st in ranked[:limit]]


# --------------------------------------------------------------------------- weather and markets

WEATHER_URL = ("https://api.open-meteo.com/v1/forecast?latitude=47.61&longitude=-122.33"
               "&current=temperature_2m,apparent_temperature,weather_code,is_day,wind_speed_10m,wind_direction_10m,"
               "wind_gusts_10m,relative_humidity_2m"
               "&hourly=temperature_2m,weather_code,precipitation_probability,rain,showers,snowfall,is_day,wind_speed_10m"
               "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
               "rain_sum,showers_sum,snowfall_sum,sunrise,sunset,"
               "wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant"
               "&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch&timezone=America%2FLos_Angeles&forecast_days=10")
# WMO weather codes -> (icon, words)
WEATHER = [((0,), "☀️", "Clear"), ((1, 2), "⛅", "Partly cloudy"), ((3,), "☁️", "Cloudy"), ((45, 48), "🌫️", "Fog"),
           ((51, 53, 55, 56, 57), "🌦️", "Drizzle"), ((61, 63, 65, 66, 67, 80, 81, 82), "🌧️", "Rain"),
           ((71, 73, 75, 77, 85, 86), "🌨️", "Snow"), ((95, 96, 99), "⛈️", "Thunderstorms")]
NIGHT_ICONS = {"☀️": "🌙", "⛅": "☁️", "🌦️": "🌧️"}  # no sun in the picture after dark
INDICES = [("^GSPC", "S&P 500"), ("^DJI", "Dow"), ("^IXIC", "Nasdaq")]


def weather_words(code, day=True):
    icon, words = next(((i, w) for codes, i, w in WEATHER if code in codes), ("🌡️", ""))
    if not day:
        icon = NIGHT_ICONS.get(icon, icon)
        words = "Clear" if code == 0 else words
    return icon, words


def total(*amounts):
    """The sum of the amounts that are known, or None when none is."""
    known = [a for a in amounts if a is not None]
    return sum(known) if known else None


def seattle_weather(fetcher):
    """Seattle's weather from Open-Meteo: now (temperature, feels-like, icon, words, code, day/night, wind,
    humidity), today's high/low/rain chance, "days" (ten days: icon, high, low, rain, inches of rain
    and of snow, sunrise, sunset, wind),
    "hourly" (every hour of those days: local time, temperature, icon, rain chance, inches, wind) and "offset" (the
    local UTC offset in seconds, to find "now" among the hours when the page is drawn)."""
    data = fetcher.json(WEATHER_URL)
    cur = data.get("current") or {}
    code = cur.get("weather_code")
    is_day = cur.get("is_day", 1) != 0
    icon, words = weather_words(code, is_day)
    daily = data.get("daily") or {}
    first = lambda key: (daily.get(key) or [None])[0]
    days = []
    for i, day in enumerate(daily.get("time") or []):
        pick = lambda key: ((daily.get(key) or [])[i:i + 1] or [None])[0]
        days.append({"date": day, "icon": weather_words(pick("weather_code"))[0], "code": pick("weather_code"),
                     "high": pick("temperature_2m_max"), "low": pick("temperature_2m_min"),
                     "rain": pick("precipitation_probability_max"),
                     "rain_in": total(pick("rain_sum"), pick("showers_sum")), "snow_in": pick("snowfall_sum"),
                     "sunrise": pick("sunrise"), "sunset": pick("sunset"),
                     "wind": pick("wind_speed_10m_max"), "gusts": pick("wind_gusts_10m_max"),
                     "wind_dir": pick("wind_direction_10m_dominant")})
    hourly, hours = data.get("hourly") or {}, []
    for i, when in enumerate(hourly.get("time") or []):
        pick = lambda key: ((hourly.get(key) or [])[i:i + 1] or [None])[0]
        hours.append({"time": when, "temp": pick("temperature_2m"),
                      "icon": weather_words(pick("weather_code"), pick("is_day") != 0)[0],
                      "rain": pick("precipitation_probability"),
                      "rain_in": total(pick("rain"), pick("showers")), "snow_in": pick("snowfall"), "wind": pick("wind_speed_10m")})
    rnd = lambda v: round(v) if v is not None else None
    return {"temp": round(cur.get("temperature_2m")), "feels": rnd(cur.get("apparent_temperature")), "icon": icon,
            "words": words, "code": code, "is_day": is_day, "wind": rnd(cur.get("wind_speed_10m")),
            "wind_dir": cur.get("wind_direction_10m"), "gusts": rnd(cur.get("wind_gusts_10m")),
            "humidity": cur.get("relative_humidity_2m"), "high": first("temperature_2m_max"),
            "low": first("temperature_2m_min"), "rain": first("precipitation_probability_max"), "days": days,
            "hourly": hours, "offset": data.get("utc_offset_seconds") or 0}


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
