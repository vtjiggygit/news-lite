"""The home page (and the section pages): a grid of cards like msn.com's start page, without the ads. It has been
the only home page layout since 2026-12-11 (the MSN and Feed switches, the news feed and the outlet list were
removed; every outlet is in the ☰ menu). It's built from the newsstand's stories (every outlet's front page, refreshed in the
background), so it makes no requests of its own.

- A picture carousel of top stories (scrolls sideways: swipe, arrows, dots, or drag with a mouse);
- "Top stories": headlines from the News outlets, three at a time;
- picture cards from every outlet, taken in turns so no outlet crowds the page;
- a headline card for each other topic (Tech, Seattle, Sports, …);
- Trending searches, Markets and Seattle's weather where MSN has its ads and games;
- live scores (lite/scores.py): this week's NFL games and India's cricket. A card with a game on goes right
  after the carousel.

The outlets take turns in an order shuffled once per build (seeded with the build's time), so the page is stable
between visits to the same build, and Back returns to the same place.
"""

import html
import random
import re
import time
import urllib.parse
from datetime import datetime

from lite import fresh as fresh_mod
from lite import scores as scores_mod
from lite import weather as weather_mod
from lite.core import FEED_MORE_JS, FEED_SUFFIX, HOME_JS, fresh_picker, page_html, trend_href, when_text

GROUP_ICONS = {"News": "📰", "Tech": "💻", "Science": "🔭", "Points & travel": "✈️", "Seattle": "🌲",
               "Sports": "🏈", "Bollywood": "🎬", "Finance": "📈"}
HERO_PATTERN = ["News", "Seattle", "Tech", "News", "Sports", "Science", "News", "Finance", "Tech",
                "Points & travel", "News", "Seattle"]
HERO_DEPTH = 3       # carousel stories come from the top three of an outlet's front page
# Freshness first (2026-12-03): the carousel is the newest stories with pictures, one per outlet and at most
# HERO_PER_GROUP from a topic, from the last HERO_WINDOWS[0] hours (widening when that gives too few); the
# old turn-taking picks fill any slides left.
HERO_SLIDES = 12
HERO_PER_GROUP = 4
HERO_WINDOWS = (3, 6, 12)
HERO_ENOUGH = 8
LIST_PAGE = 3        # headlines per page of a list card
LIST_PAGES = 3
PICTURE_CARDS = 72
FIRST_ITEMS = 14     # grid items drawn with the page; the rest are added as the reader scrolls
TOPIC_EVERY = 5      # a topic card after every this many picture cards
FINANCE_URL = "https://finance.vtjiggy.duckdns.org/"
FORECAST_URL = "https://forecast.weather.gov/MapClick.php?lat=47.61&lon=-122.33"

esc = html.escape


# Topic icons and company logos aren't pictures of the story (Slashdot, Trefis).
NOT_PICTURES = re.compile(r"fsdn\.com/sd/topics/|/logos/")
WP_SIZE = re.compile(r"-(\d{2,4})x(\d{2,4})(\.(?:jpe?g|png|webp))$", re.I)


def picture(st):
    url = st.get("lead_image") or st.get("image") or ""
    return "" if NOT_PICTURES.search(url) else url


def bigger(url, width):
    """A larger copy of a thumbnail, on image servers that make one on request (each rule was checked against
    the server). Anything else is returned as it is. The page falls back to the original if the larger one
    doesn't load."""
    parts = urllib.parse.urlsplit(url)
    host, path, query = parts.netloc, parts.path, parts.query
    height = round(width * 9 / 16)

    def with_path(new_path):
        return urllib.parse.urlunsplit(parts._replace(path=new_path))

    def with_query(new_query):
        return urllib.parse.urlunsplit(parts._replace(query=new_query))

    if host == "c.ndtvimg.com" and re.search(r"width=\d+,height=\d+", query):          # Akamai image manager
        return with_query(re.sub(r"width=\d+,height=\d+", f"width={width},height={height}", query))
    m = re.search(r"resize=(\d+)(%2C|,)(\d+)", query)
    if host in ("www.aljazeera.com", "www.cnet.com") and m and int(m.group(1)) < width:  # WordPress VIP resize
        h = round(width * int(m.group(3)) / int(m.group(1)))
        return with_query(query.replace(m.group(0), f"resize={width}{m.group(2)}{h}"))
    m = re.search(r"-(\d+)-80\.(jpe?g|png|webp)$", path)
    if host == "cdn.mos.cms.futurecdn.net" and m and int(m.group(1)) < width:            # Future plc
        return with_path(path[:m.start()] + f"-{width}-80.{m.group(2)}")
    if host == "fdn.gsmarena.com" and "/-184x111/" in path:
        return with_path(path.replace("/-184x111/", "/-952x498w6/"))
    m = re.search(r"size_(\d+)x(\d+)", path)
    if host == "i.pcmag.com" and m and int(m.group(1)) < width:
        return with_path(path.replace(m.group(0), f"size_{width}x{round(width * int(m.group(2)) / int(m.group(1)))}"))
    if host == "g.foolcdn.com":
        return with_query(re.sub(r"(^|&)w=\d+", rf"\g<1>w={width}", query))
    if host == "s.yimg.com" and "/https%3A" in path:                                    # Yahoo's resizer: the original
        return urllib.parse.unquote(path[path.index("/https%3A") + 1:])
    m = WP_SIZE.search(path)
    if host == "cdn.arstechnica.net" and m and int(m.group(1)) < width:
        w, h = int(m.group(1)), int(m.group(2))
        size = "-1152x648" if abs(h / w - 0.5625) < 0.01 else ""                      # 16:9 copy, else the original
        return with_path(path[:m.start()] + size + m.group(3))
    if host in ("cdn.geekwire.com", "247wallst.com") and m and int(m.group(1)) < 600:  # the original upload
        return with_path(path[:m.start()] + m.group(3))
    return url


def img_tag(st, width, eager=False):
    """The story's picture as large as `width`, falling back to the original address if the larger copy fails,
    and shown whole (not cropped and blown up) if it's small, like a logo."""
    small = picture(st)
    big = bigger(small, width)
    load = 'fetchpriority="high"' if eager else 'loading="lazy"'
    fallback = (f' data-small="{esc(small)}" onerror="if(this.dataset.small){{this.style.display=\'\';'
                f'this.src=this.dataset.small;this.removeAttribute(\'data-small\')}}"' if big != small else "")
    return (f'<img src="{esc(big)}" alt="" {load} draggable="false"{fallback} '
            f'onload="if(this.naturalWidth&&this.naturalWidth<360)this.classList.add(\'tiny\')">')


# --------------------------------------------------------------------------- choosing the stories

def section_slug(group):
    """"Points & travel" -> "points-travel": the section page's address, /section/<slug>."""
    return re.sub(r"[^a-z0-9]+", "-", group.lower()).strip("-")


def section_chips(groups, current=None):
    """A row of buttons for the home page ("All") and each section's page."""
    chips = [f'<a href="/"{" class=on" if not current else ""}>All</a>'] + [
        f'<a href="/section/{section_slug(g)}"{" class=on" if g == current else ""}>'
        f'<span aria-hidden="true">{GROUP_ICONS.get(g, "🗞️")}</span>{esc(g)}</a>' for g in groups]
    return f'<nav class="msec" aria-label="Sections">{"".join(chips)}</nav>'


def fresh_hero(pool, now=None, per_group=HERO_PER_GROUP):
    """The carousel's newest-first picks from `pool` ([(site, story)] newest first)."""
    now = now or time.time()
    for hours in HERO_WINDOWS:
        hero, outlets, groups = [], set(), {}
        for site, st in pool:
            when, _ = fresh_mod.story_time(st)
            if not when or now - when.timestamp() > hours * 3600:
                break
            if (not picture(st) or site.slug in outlets or groups.get(site.group, 0) >= per_group
                    or (st.get("kicker") or "").lower() in ("deals", "sponsored")):
                continue
            hero.append((site, st))
            outlets.add(site.slug)
            groups[site.group] = groups.get(site.group, 0) + 1
            if len(hero) == HERO_SLIDES:
                break
        if len(hero) >= HERO_ENOUGH:
            return hero
    return hero


def build(stands, seed, pool=None, per_group=HERO_PER_GROUP):
    """stands: [(site, [story])] in landing-page order -> {"hero", "top", "cards", "topics": [(group, items)]},
    each item a (site, story). `pool`: every story newest first, for the carousel."""
    rng = random.Random(seed)
    groups = list(dict.fromkeys(site.group for site, _ in stands))
    by_group = {g: [(site, stories) for site, stories in stands if site.group == g] for g in groups}
    for outlets in by_group.values():
        rng.shuffle(outlets)
    turn = {g: 0 for g in groups}
    used = set()

    def pick(group, need_picture=False, depth=None):
        """The next unused story from the group's outlets, in turns."""
        outlets = by_group.get(group) or []
        for i in range(len(outlets)):
            site, stories = outlets[(turn[group] + i) % len(outlets)]
            for st in stories[:depth]:
                if st["link"] not in used and (picture(st) or not need_picture):
                    used.add(st["link"])
                    turn[group] = (turn[group] + i + 1) % len(outlets)
                    return site, st
        return None

    hero = fresh_hero(pool or [], per_group=per_group)
    used.update(st["link"] for _, st in hero)
    pattern = HERO_PATTERN if len(groups) > 1 else groups * HERO_SLIDES  # a section page: its own group only
    hero += [item for item in (pick(g, True, HERO_DEPTH) for g in pattern[:HERO_SLIDES - len(hero)]) if item]
    top = [item for item in (pick("News") for _ in range(LIST_PAGE * LIST_PAGES)) if item]

    # Picture cards: every outlet in turn (one story per outlet per round), in a shuffled order.
    everyone = [(site, stories) for site, stories in stands]
    rng.shuffle(everyone)
    cards, rounds = [], 0
    while len(cards) < PICTURE_CARDS and rounds < 8:
        added = 0
        for site, stories in everyone:
            st = next((s for s in stories if s["link"] not in used and picture(s)), None)
            if st:
                used.add(st["link"])
                cards.append((site, st))
                added += 1
                if len(cards) == PICTURE_CARDS:
                    break
        rounds += 1
        if not added:
            break

    topics = []
    for g in groups:
        if g == "News":
            continue
        items = [item for item in (pick(g) for _ in range(LIST_PAGE * LIST_PAGES)) if item]
        if len(items) >= LIST_PAGE:
            topics.append((g, items))
    return {"hero": hero, "top": top, "cards": cards, "topics": topics}


# --------------------------------------------------------------------------- drawing it

def href(st):
    return esc(st["link"] + FEED_SUFFIX)


def source_line(site, st, show_time=True):
    when = when_text(st) if show_time else ""
    return (f'<span class="msrc"><i style="--c:{site.accent}" aria-hidden="true">{esc(site.brand[0])}</i>'
            f'{esc(site.name)}{f" · {esc(when)}" if when else ""}</span>')


def live(st):
    return '<span class="live">LIVE</span>' if st.get("live") else ""


def hero_html(items):
    slides, dots = [], []
    for i, (site, st) in enumerate(items):
        slides.append(f'<a class="slide" href="{href(st)}" style="--c:{site.accent}" draggable="false">'
                      f'<b class="fallback">{esc(site.name)}</b>'
                      f'{img_tag(st, 1200, eager=i == 0)}<span class="shade"></span>'
                      f'<span class="cap">{source_line(site, st)}<span class="t">{live(st)}{esc(st["title"])}</span></span></a>')
        dots.append(f'<button type="button" aria-label="Story {i + 1}"{" class=on" if i == 0 else ""}></button>')
    return (f'<section class="mhero" aria-label="Top stories"><div class="htrack">{"".join(slides)}</div>'
            '<button type="button" class="harr prev" aria-label="Previous story">‹</button>'
            '<button type="button" class="harr next" aria-label="Next story">›</button>'
            f'<div class="hdots">{"".join(dots)}</div></section>')


def card_html(site, st):
    kicker = f'<small>{esc(st["kicker"])}</small>' if st.get("kicker") else ""
    return (f'<a class="mc mcard" href="{href(st)}" style="--c:{site.accent}"><span class="mimg">'
            f'<b class="fallback">{esc(site.name)}</b>'
            f'{img_tag(st, 800)}</span>'
            f'<span class="mx">{source_line(site, st)}<span class="t">{live(st)}{esc(st["title"])}</span>{kicker}</span></a>')


def list_html(title, icon, items, see_all=None, title_href=None):
    pages = [items[i:i + LIST_PAGE] for i in range(0, len(items), LIST_PAGE)]
    body = "".join('<div class="mpage">' + "".join(
        f'<a class="mli" href="{href(st)}">{source_line(site, st)}<span class="t">{live(st)}{esc(st["title"])}</span></a>'
        for site, st in page) + "</div>" for page in pages)
    foot = ""
    if len(pages) > 1:
        dots = "".join(f'<button type="button" aria-label="Page {i + 1}"{" class=on" if i == 0 else ""}></button>'
                       for i in range(len(pages)))
        foot = (f'<div class="mfoot"><span class="mdots">{dots}</span>'
                '<button type="button" class="mmore">More ›</button></div>')
    link = f'<a class="msee" href="{esc(see_all)}">See all ›</a>' if see_all else ""
    name = f'<a class="mhl" href="{esc(title_href)}">{esc(title)} ›</a>' if title_href else esc(title)
    return (f'<section class="mc mlist"><h2 class="mh"><span aria-hidden="true">{icon}</span>{name}{link}</h2>'
            f'<div class="mpages">{body}</div>{foot}</section>')


def trending_html(extras):
    searches = (extras or {}).get("searches") or []
    if not searches:
        return ""
    rows = "".join(f'<li><a href="{esc(trend_href(t["query"]))}"><span class="n">{i}</span><span class="tt">{esc(t["term"])}</span>'
                   f'<small>{t["count"] or ""}{" stories" if t["count"] > 1 else " story" if t["count"] == 1 else ""}</small></a></li>'
                   for i, t in enumerate(searches[:8], 1))
    return (f'<section class="mc mtrend"><h2 class="mh"><span aria-hidden="true">🔥</span>Trending searches</h2>'
            f'<ol>{rows}</ol><p class="mnote">From Google Trends · tap to search every outlet</p></section>')


def markets_html(extras):
    rows = []
    for m in (extras or {}).get("markets") or []:
        up = m["pct"] >= 0
        rows.append(f'<span class="mrow"><span class="nm">{esc(m["name"])}</span><span class="px">{m["price"]:,.2f}</span>'
                    f'<span class="{"up" if up else "dn"}">{"▲" if up else "▼"} {abs(m["pct"]):.2f}%</span></span>')
    if not rows:
        return ""
    return (f'<a class="mc mmarkets" href="{FINANCE_URL}"><h2 class="mh"><span aria-hidden="true">📈</span>Markets</h2>'
            f'{"".join(rows)}<span class="mnote">Open Classic Finance ›</span></a>')


def weather_html(extras):
    w = (extras or {}).get("weather")
    if not w:
        return ""
    code = w.get("code") or 0
    sky = "clear" if code in (0, 1) else "cloud" if code in (2, 3, 45, 48) else "rain"
    days = []
    for i, d in enumerate((w.get("days") or [])[:5]):
        try:
            name = "Today" if i == 0 else datetime.strptime(d["date"], "%Y-%m-%d").strftime("%a")
        except (KeyError, ValueError):
            continue
        hi = round(d["high"]) if d.get("high") is not None else "–"
        lo = round(d["low"]) if d.get("low") is not None else "–"
        days.append(f'<span class="day"><b>{name}</b><span class="ic">{d.get("icon", "")}</span>{hi}°<small>{lo}°</small></span>')
    hi_lo = (f'H {round(w["high"])}° · L {round(w["low"])}°' if w.get("high") is not None and w.get("low") is not None else "")
    words = weather_mod.rain_words((w.get("days") or [None])[0])
    rain = f" · {words}" if words else ""
    return (f'<a class="mc mweather {sky}" href="{FORECAST_URL}" rel="noopener noreferrer">'
            f'<h2 class="mh"><span aria-hidden="true">🌲</span>Seattle</h2>'
            f'<span class="now"><span class="ic">{w["icon"]}</span><span class="temp">{w["temp"]}°</span>'
            f'<span class="desc">{esc(w["words"])}<small>{hi_lo}{rain}</small></span></span>'
            f'<span class="days">{"".join(days)}</span><span class="mnote">Forecast from the National Weather Service ›</span></a>')


def render(sites, stands, failed, fetched, extras=None, minutes=0, scores=None, fresh=None, section=None,
           weather_top=False):
    """`fresh`: {"latest": [(site, story)] newest first, "all": every story newest first, "newest": Unix time}
    (lite/latest.py). `section`: a group's name for its own page (/section/<slug>), whose `stands` and `fresh`
    hold only that group's outlets. `weather_top`: the "Weather on top" flag (lite/weather.py): the weather panel
    above everything, instead of the weather card in the grid."""
    from lite import latest as latest_mod
    fresh = fresh or {}
    top_weather = weather_mod.top_html(extras) if weather_top else ""
    groups = list(dict.fromkeys(site.group for site in sites))
    if section:
        extras = {"weather": (extras or {}).get("weather") if section == "Seattle" else None,
                  "markets": (extras or {}).get("markets") if section == "Finance" else None}
        scores = scores if section == "Sports" else None
    picks = build(stands, int(fetched), fresh.get("all"), per_group=HERO_SLIDES if section else HERO_PER_GROUP)
    in_hero = {st["link"] for _, st in picks["hero"]}
    latest = [(site, st) for site, st in fresh.get("all") or [] if st["link"] not in in_hero][:latest_mod.LATEST_CARD]
    cards = [card_html(site, st) for site, st in picks["cards"]]
    topics = [list_html(g, GROUP_ICONS.get(g, "🗞️"), items, title_href=None if section else f"/section/{section_slug(g)}")
              for g, items in picks["topics"]]
    nfl, cricket = scores_mod.nfl_card(scores), scores_mod.cricket_card(scores)
    # Scores with a game on come right after the carousel; otherwise they sit among the first cards.
    live = [c for c in (cricket, nfl) if scores_mod.is_live(c)]
    later = [c for c in (nfl, cricket) if c and c not in live]

    items = []
    if picks["hero"]:
        items.append(hero_html(picks["hero"]))
    if latest:
        items.append(list_html("Latest", "🕒", latest, see_all=None if section else "/latest"))
    items += live
    items += cards[:1]
    items.append(trending_html(extras) if not section else "")
    items += later[:1]
    if picks["top"]:
        items.append(list_html("Top stories", "📰", picks["top"]))
    items += later[1:]
    items += cards[1:3]
    items.append(markets_html(extras))
    items += cards[3:6]
    items.append("" if top_weather else weather_html(extras))
    rest = cards[6:]
    for i, card in enumerate(rest):
        items.append(card)
        if (i + 1) % TOPIC_EVERY == 0 and topics:
            items.append(topics.pop(0))
    items += topics
    items = [x for x in items if x]

    grid = "".join(items[:FIRST_ITEMS])
    if len(items) > FIRST_ITEMS:
        grid += '<template id="feed-more">' + "".join(items[FIRST_ITEMS:]) + "</template>"
    today = datetime.now().strftime("%A, %B %d").replace(" 0", " ")
    updated = datetime.fromtimestamp(fetched).strftime("%I:%M %p").lstrip("0")
    here = f"/section/{section_slug(section)}" if section else "/"
    heading = (f'<h1 class="msh"><span aria-hidden="true">{GROUP_ICONS.get(section, "🗞️")}</span>{esc(section)}</h1>'
               if section else "")
    parts = [MSN_CSS, scores_mod.SCORES_CSS, latest_mod.LATEST_CSS,
             weather_mod.WEATHER_CSS + top_weather if top_weather else "", section_chips(groups, section), heading,
             f'<div class="mtop"><span><b>{today}</b> · Updated {updated}</span><span class="mtools">'
             f'{fresh_picker(minutes, here)}</span></div>',
             f'<div class="mgrid">{grid}</div><div id="feed-end"></div>']
    if failed:
        parts.append(f'<p class="fnote">Couldn’t load {esc(", ".join(s.name for s in failed))} right now.</p>')
    if not stands:
        parts.append(f'<p class="err">Nothing from the last {fresh_mod.SHORT[minutes]}.</p>' if minutes else
                     '<p class="err">The news couldn’t be loaded. Pull to refresh.</p>')
    parts.append(FEED_MORE_JS + HOME_JS + MSN_JS + scores_mod.SCORES_JS)
    w = (extras or {}).get("weather")
    right = "" if top_weather else (f'<span class="mwx" title="{esc(w["words"])}">{w["icon"]} {w["temp"]}° <span>Seattle</span></span>' if w else "")
    title = f"{section} · News Lite" if section else "News Lite"
    return page_html(None, title, "".join(parts), right=right, layout="msn")


# --------------------------------------------------------------------------- style and behaviour

MSN_CSS = """<style>
:root{--page:#f1f3f5;--cardbg:#fff;--shadow:0 1px 2px rgba(0,0,0,.06),0 2px 8px rgba(0,0,0,.06)}
@media (prefers-color-scheme:dark){:root{--page:#0c0c0d;--cardbg:#1b1b1d;--shadow:none}}
body.msn{background:var(--page)}
body.msn main{max-width:1340px;padding:0 16px 48px}
.mwx{color:var(--fg);font-size:15px;font-weight:600;white-space:nowrap}
@media (max-width:380px){.mwx span{display:none}}
.msearch{display:none}
@media (min-width:760px){
 body.msn .msearch{display:flex;align-items:center;gap:10px;flex:1;max-width:640px;height:40px;margin:0 6px 0 18px;
  padding:0 16px;border-radius:20px;background:var(--card);color:var(--muted)}
 body.msn .msearch:focus-within{outline:2px solid var(--accent);background:var(--bg)}
 body.msn .msearch svg{flex:none;width:19px;height:19px}
 body.msn .msearch input{flex:1;min-width:0;height:100%;border:0;background:none;color:var(--fg);font:inherit;font-size:16px;outline:none}
 body.msn .msearch-icon{display:none}}
.mtop{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;padding:10px 2px;color:var(--muted);font-size:14px}
.mtop b{color:var(--fg);font-weight:600}
.mtools{display:flex;align-items:center;gap:12px;margin-left:auto}
.mgrid{display:grid;grid-template-columns:minmax(0,1fr);gap:16px}
@media (min-width:640px){.mgrid{grid-template-columns:repeat(2,minmax(0,1fr));grid-auto-rows:400px;grid-auto-flow:dense}
 .mhero{grid-column:span 2}}
@media (min-width:980px){.mgrid{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media (min-width:1260px){.mgrid{grid-template-columns:repeat(4,minmax(0,1fr))}}
.mc{display:flex;flex-direction:column;min-width:0;background:var(--cardbg);border-radius:14px;overflow:hidden;
 box-shadow:var(--shadow);color:var(--fg)}
@media (prefers-color-scheme:dark){.mc{border:1px solid #262628}}
a.mc:hover .t,.mli:hover .t{text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:3px}
.msrc{display:flex;align-items:center;gap:7px;min-width:0;color:var(--muted);font-size:13px;line-height:1.3;white-space:nowrap;
 overflow:hidden;text-overflow:ellipsis}
.msrc i{flex:none;width:18px;height:18px;border-radius:4px;background:var(--c);color:#fff;font:700 11px/18px
 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-style:normal;text-align:center}
.fallback{position:absolute;left:14px;right:14px;bottom:12px;color:#fff;font-size:15px;font-weight:700;opacity:.9}
.mimg{position:relative;flex:none;aspect-ratio:16/9;overflow:hidden;
 background:linear-gradient(135deg,var(--c),color-mix(in srgb,var(--c) 45%,#000))}
.mimg img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;background:var(--card)}
.mimg img.tiny,.slide img.tiny{object-fit:contain;padding:6% 10%;background:transparent}
.mcard .mx{display:flex;flex-direction:column;gap:7px;flex:1;min-height:0;padding:12px 16px 14px}
.mcard .t{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;font-size:19px;
 font-weight:600;line-height:1.32}
.mcard small{margin-top:auto;color:var(--muted);font-size:12.5px}
a.mcard:visited .t,.mli:visited .t{color:var(--muted)}
/* the carousel */
.mhero{position:relative;min-width:0;border-radius:14px;overflow:hidden;background:#1d1d1f;aspect-ratio:4/3;box-shadow:var(--shadow)}
@media (min-width:640px){.mhero{aspect-ratio:auto}}
.htrack{display:flex;height:100%;overflow-x:auto;overflow-y:hidden;scroll-snap-type:x mandatory;scrollbar-width:none;
 overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch}
.htrack::-webkit-scrollbar{display:none}
.htrack.dragging{scroll-snap-type:none;cursor:grabbing}
.slide{position:relative;flex:0 0 100%;height:100%;scroll-snap-align:start;scroll-snap-stop:always;color:#fff;
 background:linear-gradient(135deg,var(--c),color-mix(in srgb,var(--c) 40%,#000));-webkit-user-drag:none;user-select:none}
.slide .fallback{top:16px;bottom:auto}
.slide img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.shade{position:absolute;inset:0;background:linear-gradient(to top,rgba(0,0,0,.85) 0,rgba(0,0,0,.45) 42%,rgba(0,0,0,0) 72%)}
.cap{position:absolute;left:0;right:0;bottom:0;display:flex;flex-direction:column;gap:8px;padding:16px 18px 38px}
.cap .msrc{color:rgba(255,255,255,.9)}
.cap .t{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;font-size:22px;font-weight:700;
 line-height:1.25;text-shadow:0 1px 3px rgba(0,0,0,.4)}
@media (min-width:640px){.cap{padding:20px 26px 44px}.cap .t{font-size:28px}}
.harr{position:absolute;top:50%;z-index:2;display:none;width:38px;height:58px;margin-top:-29px;border:0;border-radius:8px;
 background:rgba(255,255,255,.88);color:#111;font-size:30px;line-height:1;cursor:pointer;box-shadow:0 1px 4px rgba(0,0,0,.3)}
.harr.prev{left:10px}.harr.next{right:10px}
@media (hover:hover){.harr{display:block}}
.hdots{position:absolute;left:50%;bottom:13px;z-index:2;display:flex;gap:5px;padding:6px 9px;border-radius:999px;
 background:rgba(0,0,0,.4);transform:translateX(-50%)}
.hdots button{width:7px;height:7px;padding:0;border:0;border-radius:4px;background:rgba(255,255,255,.55);cursor:pointer;
 transition:width .2s}
.hdots button.on{width:20px;background:#fff}
/* headline lists */
.mh{display:flex;align-items:center;gap:9px;margin:0;padding:15px 18px 6px;font-size:17px;font-weight:700}
.mlist .mpages{display:flex;flex:1;min-height:0;overflow-x:auto;scroll-snap-type:x mandatory;scrollbar-width:none;
 overscroll-behavior-x:contain}
.mlist .mpages::-webkit-scrollbar{display:none}
.mpage{flex:0 0 100%;display:flex;flex-direction:column;gap:2px;padding:0 18px;scroll-snap-align:start}
.mli{display:flex;flex-direction:column;gap:5px;padding:10px 0;border-bottom:1px solid var(--line)}
.mli:last-child{border-bottom:0}
.mli .t{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:16px;font-weight:600;
 line-height:1.35}
.mfoot{display:flex;align-items:center;justify-content:space-between;padding:6px 18px 12px}
.mdots{display:flex;gap:6px}
.mdots button{width:8px;height:8px;padding:0;border:0;border-radius:50%;background:var(--line);cursor:pointer}
.mdots button.on{background:var(--muted)}
.msec{display:flex;flex-wrap:wrap;gap:7px;padding:12px 2px 2px}
.msec a{display:flex;align-items:center;gap:5px;padding:6px 12px;border-radius:999px;background:var(--cardbg);
 box-shadow:var(--shadow);font-size:14px;font-weight:600;color:var(--fg)}
.msec a.on{background:var(--fg);color:var(--page)}
.msh{display:flex;align-items:center;gap:10px;margin:14px 2px 0;font-size:26px}
.mhl{color:inherit}.mhl:hover{text-decoration:underline}
.msee{margin-left:auto;color:var(--accent);font-size:14px;font-weight:600}
.mmore{border:0;background:none;color:var(--accent);font:inherit;font-size:14px;font-weight:600;cursor:pointer;padding:6px 0}
/* trending, markets, weather */
.mtrend ol{list-style:none;margin:0;padding:2px 18px 0;flex:1;min-height:0;overflow:hidden}
.mtrend li a{display:flex;align-items:center;gap:12px;padding:8px 0;border-bottom:1px solid var(--line)}
.mtrend li:last-child a{border-bottom:0}
.mtrend .n{flex:none;width:22px;color:var(--muted);font-weight:700;text-align:center}
.mtrend .tt{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600;font-size:15.5px}
.mtrend small{flex:none;color:var(--muted);font-size:12.5px}
.mnote{margin:auto 0 0;padding:8px 18px 14px;color:var(--muted);font-size:12.5px}
.mmarkets .mrow{display:flex;align-items:baseline;gap:10px;margin:0 18px;padding:14px 0;border-bottom:1px solid var(--line)}
.mmarkets .nm{flex:1;font-weight:700}
.mmarkets .px{font-variant-numeric:tabular-nums;color:var(--muted);font-size:15px}
.mmarkets .up,.mmarkets .dn{min-width:82px;text-align:right;font-weight:700;font-variant-numeric:tabular-nums}
.mmarkets .up{color:#188038}.mmarkets .dn{color:#c5221f}
@media (prefers-color-scheme:dark){.mmarkets .up{color:#81c995}.mmarkets .dn{color:#f28b82}}
.mweather{color:#fff;background:linear-gradient(160deg,#3b82c4,#1f4f86)}
.mweather.cloud{background:linear-gradient(160deg,#6b7a8f,#3d4757)}
.mweather.rain{background:linear-gradient(160deg,#4a5a70,#232c3a)}
.mweather .mnote{color:rgba(255,255,255,.75)}
.mweather .now{display:flex;align-items:center;gap:14px;padding:6px 18px}
.mweather .now .ic{font-size:46px;line-height:1}
.mweather .temp{font-size:52px;font-weight:300;line-height:1}
.mweather .desc{display:flex;flex-direction:column;font-weight:600;font-size:17px}
.mweather .desc small{font-weight:400;font-size:13.5px;opacity:.85}
.mweather .days{display:grid;grid-template-columns:repeat(5,1fr);gap:4px;margin:14px 12px 0;padding:12px 0;
 border-top:1px solid rgba(255,255,255,.25)}
.mweather .day{display:flex;flex-direction:column;align-items:center;gap:2px;font-size:14px;font-weight:600}
.mweather .day b{font-size:12.5px;font-weight:600;opacity:.85}
.mweather .day .ic{font-size:22px}
.mweather .day small{opacity:.75;font-weight:400}
@media (max-width:639px){.mlist .mpages{min-height:auto}.mtrend ol{max-height:none}}
</style>"""

# The carousel: arrows and dots move a story at a time (wrapping round), the dots follow swipes and scrolling,
# and a mouse can drag it (a drag doesn't open the story). The headline cards' dots and "More ›" page through
# them; they're handled by delegation so cards added later work too.
MSN_JS = """<script>(function(){
function pageOf(tr){return Math.round(tr.scrollLeft/Math.max(1,tr.clientWidth))}
function goTo(tr,i){var n=tr.children.length;i=(i%n+n)%n;tr.scrollTo({left:i*tr.clientWidth,behavior:'smooth'})}
function markDots(tr,dots){var i=pageOf(tr);dots.forEach(function(d,j){d.classList.toggle('on',j===i)})}
document.querySelectorAll('.mhero').forEach(function(h){
 var tr=h.querySelector('.htrack'),dots=[].slice.call(h.querySelectorAll('.hdots button')),t;
 tr.addEventListener('scroll',function(){clearTimeout(t);t=setTimeout(function(){markDots(tr,dots)},60)},{passive:true});
 h.querySelector('.prev').addEventListener('click',function(){goTo(tr,pageOf(tr)-1)});
 h.querySelector('.next').addEventListener('click',function(){goTo(tr,pageOf(tr)+1)});
 dots.forEach(function(d,j){d.addEventListener('click',function(){goTo(tr,j)})});
 var down=false,moved=false,x0=0,s0=0;
 tr.addEventListener('pointerdown',function(e){if(e.pointerType!=='mouse'||e.button!==0)return;
  down=true;moved=false;x0=e.clientX;s0=tr.scrollLeft});
 addEventListener('pointermove',function(e){if(!down)return;var dx=e.clientX-x0;
  if(!moved&&Math.abs(dx)>6){moved=true;tr.classList.add('dragging')}if(moved)tr.scrollLeft=s0-dx});
 addEventListener('pointerup',function(e){if(!down)return;down=false;if(!moved)return;
  var dx=e.clientX-x0,w=tr.clientWidth,i=Math.round(s0/w)+(dx<-w*0.12?1:dx>w*0.12?-1:0);
  tr.classList.remove('dragging');goTo(tr,Math.max(0,Math.min(tr.children.length-1,i)))});
 tr.addEventListener('click',function(e){if(moved){e.preventDefault();e.stopPropagation();moved=false}},true);
 tr.addEventListener('dragstart',function(e){e.preventDefault()});
 var from=null;tr.addEventListener('touchstart',function(){from=pageOf(tr)},{passive:true});
 tr.addEventListener('scroll',function(){if(from===null)return;var w=tr.clientWidth,lo=(from-1)*w,hi=(from+1)*w;
  if(tr.scrollLeft>hi+1||tr.scrollLeft<lo-1){tr.style.overflowX='hidden';tr.scrollLeft=Math.max(lo,Math.min(hi,tr.scrollLeft));
   requestAnimationFrame(function(){tr.style.overflowX=''})}},{passive:true});
 tr.addEventListener('scrollend',function(){from=null});
});
document.addEventListener('click',function(e){var b=e.target.closest('.mlist .mdots button, .mlist .mmore');if(!b)return;
 var c=b.closest('.mlist'),tr=c.querySelector('.mpages');
 if(b.classList.contains('mmore'))goTo(tr,pageOf(tr)+1);
 else goTo(tr,[].indexOf.call(b.parentNode.children,b))});
var st;document.addEventListener('scroll',function(e){var tr=e.target;
 if(!tr.classList||!tr.classList.contains('mpages'))return;clearTimeout(st);
 st=setTimeout(function(){markDots(tr,[].slice.call(tr.parentNode.querySelectorAll('.mdots button')))},60)},true);
})()</script>"""
