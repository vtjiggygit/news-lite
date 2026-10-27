"""The ☰ menu: a drawer from the left on the home page, search and the outlets' front pages. Its content is
fetched from /menu when it's first opened, so pages don't carry it and it's current (trending, newest stories,
the layout switches as they are now):

search; Home, Trending, Surprise me (a random story) and Classic Finance; Seattle's weather and the markets;
trending searches; every news site, grouped by topic; the newest stories; and the home page's layout switches.
"""

import html
import random
from datetime import datetime, timezone

from lite.core import SEARCH_ICON, ago, feed_switch, msn_switch, trend_href

esc = html.escape
JUST_IN = 6
TRENDING = 8


def newest(stands, count=JUST_IN):
    """The newest dated stories, one per outlet."""
    now = datetime.now(timezone.utc)
    dated = sorted(((site, st) for site, stories in stands for st in stories
                    if st.get("published") and st["published"] <= now),
                   key=lambda item: item[1]["published"], reverse=True)
    picked, outlets = [], set()
    for site, st in dated:
        if site.slug not in outlets:
            outlets.add(site.slug)
            picked.append((site, st))
            if len(picked) == count:
                break
    return picked


def random_story(stands):
    pool = [st for _, stories in stands for st in stories]
    return random.choice(pool) if pool else None


def render_menu(sites, stands, extras, msn_on, feed_on):
    parts = ['<form class="dsearch" action="/search" method="get" role="search">' + SEARCH_ICON +
             '<input type="search" name="q" placeholder="Search all outlets" aria-label="Search all outlets" '
             'enterkeyhint="search" autocomplete="off"></form>',
             '<div class="dsec">'
             '<a class="dlink" href="/"><span class="e">🏠</span>Home</a>'
             '<a class="dlink" href="/search"><span class="e">🔥</span>Trending &amp; search</a>'
             '<a class="dlink" href="/random"><span class="e">🎲</span>Surprise me<small>a random story</small></a>'
             '<a class="dlink" href="https://finance.vtjiggy.duckdns.org/"><span class="e">📈</span>Classic Finance'
             '<small>↗</small></a></div>']

    weather, markets = (extras or {}).get("weather"), (extras or {}).get("markets") or []
    if weather or markets:
        rows = []
        if weather:
            hi_lo = (f' · H {round(weather["high"])}° L {round(weather["low"])}°'
                     if weather.get("high") is not None and weather.get("low") is not None else "")
            rows.append(f'<span class="dwx"><b>{weather["icon"]} {weather["temp"]}°</b> Seattle · {esc(weather["words"])}{hi_lo}</span>')
        if markets:
            rows.append('<span class="dmk">' + "".join(
                f'<span>{esc(m["name"])} <b class="{"up" if m["pct"] >= 0 else "dn"}">'
                f'{"+" if m["pct"] >= 0 else "−"}{abs(m["pct"]):.2f}%</b></span>' for m in markets) + "</span>")
        parts.append(f'<div class="dsec"><h3>Today</h3>{"".join(rows)}</div>')

    searches = (extras or {}).get("searches") or []
    if searches:
        parts.append('<div class="dsec"><h3>Trending now</h3><div class="dtrend">' + "".join(
            f'<a href="{esc(trend_href(t["query"]))}">{esc(t["term"])}</a>' for t in searches[:TRENDING]) + "</div></div>")

    groups = {}
    for site in sites:
        groups.setdefault(site.group, []).append(site)
    parts.append(f'<div class="dsec"><h3>News sites · {len(sites)}</h3>')
    for group, members in groups.items():
        parts.append(f'<details class="dgrp" open><summary>{esc(group)}<small>{len(members)}</small></summary><div class="dout">'
                     + "".join(f'<a href="{site.home}" data-home style="--c:{site.accent}" title="{esc(site.tagline)}">'
                               f'<i aria-hidden="true"></i><span>{esc(site.name)}</span></a>' for site in members)
                     + "</div></details>")
    parts.append("</div>")

    fresh = newest(stands)
    if fresh:
        parts.append('<div class="dsec"><h3>Just in</h3>' + "".join(
            f'<a class="dnew" href="{esc(st["link"])}"><small><i style="--c:{site.accent}"></i>{esc(site.name)} · '
            f'{esc(ago(st["published"]))}</small>{esc(st["title"])}</a>' for site, st in fresh) + "</div>")

    parts.append('<div class="dsec"><h3>Home page layout</h3><div class="dswitches">'
                 f'{msn_switch(msn_on)}{feed_switch(feed_on)}</div>'
                 '<p class="dnote">MSN: a grid of cards with a picture carousel. Feed: a row of stories per outlet. '
                 'Both off: the list of outlets.</p></div>')
    return "".join(parts)
