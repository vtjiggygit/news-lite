"""Live scores on the MSN home page: this week's NFL games, and India's men's international cricket (Tests,
ODIs and T20Is). Both come from ESPN's public JSON feeds, the same ones the Lumen hub's Sports tab reads.

- Scores are fetched in the background, never while a page waits: every 30 s (cricket 60 s) while a game is on
  and someone has looked in the last 10 minutes, every 10 minutes otherwise.
- The page asks /scores for new cards while a game is on, so the scores move without a reload.
- ESPN's cricket feed only carries the last day or two of matches, so India's matches are remembered in
  scores_state.json (gitignored): the card still shows the last result after the feed drops it, and the next
  match of the series is looked up on the series' own scoreboard.
"""

import html
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

NFL_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
CRICKET_URL = ("https://site.web.api.espn.com/apis/v2/scoreboard/header?sport=cricket&region=us&lang=en"
               "&contentorigin=espn")
SERIES_URL = "https://site.api.espn.com/apis/site/v2/sports/cricket/{league}/scoreboard"
INDIA = "India"                                     # ESPN's name for the men's team ("India Women", "India A" aren't it)
CRICKET_FORMATS = {"1": "Test", "2": "ODI", "3": "T20I"}  # internationalClassId
INDIA_FIXTURES = "https://www.espn.in/cricket/scores/team/6/india"
NFL_SCORES = "https://www.espn.com/nfl/scoreboard"
HOME_TEAM = "SEA"                                   # the Seahawks' game comes first among games in the same state

NFL_LIVE_EVERY = 30
CRICKET_LIVE_EVERY = 60
IDLE_EVERY = 600
RETRY_EVERY = 120
WATCHED = 600            # fast refreshes only while someone has looked at the page this recently
SOON = 900               # a game starting this soon counts as on
SERIES_EVERY = 3 * 3600  # how often a remembered series' scoreboard is read
REMEMBER_DAYS = 21
NFL_PAGE = 4             # games per page of the NFL card
CRICKET_PAGE = 2
CRICKET_SHOWN = 4

esc = html.escape


def iso_ts(text):
    """ESPN's "2026-11-26T22:00Z" / "2026-11-26T22:00:00Z" -> a Unix time, or 0."""
    try:
        return datetime.fromisoformat((text or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def small_logo(url, size=56):
    """ESPN's 500px team logos through its own resizer."""
    m = re.match(r"https://a\.espncdn\.com(/i/teamlogos/[^?#]+\.png)$", url or "")
    return f"https://a.espncdn.com/combiner/i?img={m.group(1)}&h={size}&w={size}" if m else (url or "")


def truthy(value):
    return value is True or str(value).lower() == "true"  # the series scoreboard says "false" as a string


# --------------------------------------------------------------------------- the NFL

def nfl_week(data):
    """ "Week 12", or the playoff round's name from the league calendar."""
    week = str((data.get("week") or {}).get("number") or "")
    kind = str((data.get("season") or {}).get("type") or "")
    for part in ((data.get("leagues") or [{}])[0].get("calendar") or []):
        if str(part.get("value")) == kind:
            for entry in part.get("entries") or []:
                if str(entry.get("value")) == week and entry.get("label"):
                    return entry["label"] if kind != "1" else f"Preseason {entry['label']}"
    return f"Week {week}" if week else ""


def nfl_games(data):
    games = []
    for ev in data.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        status = comp.get("status") or ev.get("status") or {}
        kind = status.get("type") or {}
        state = kind.get("state") if kind.get("state") in ("pre", "in", "post") else "pre"
        sides = sorted(comp.get("competitors") or [], key=lambda c: c.get("homeAway") != "away")  # away team first
        if len(sides) != 2:
            continue
        situation = comp.get("situation") or {}
        has_ball = str(situation.get("possession") or "")
        teams = []
        for c in sides:
            t = c.get("team") or {}
            record = next((r.get("summary") for r in c.get("records") or [] if r.get("type") == "total"), "") or ""
            teams.append({"name": t.get("shortDisplayName") or t.get("name") or t.get("abbreviation") or "?",
                          "abbr": t.get("abbreviation") or "", "logo": small_logo(t.get("logo")),
                          "score": str(c.get("score") or "0") if state != "pre" else "", "detail": record,
                          "winner": truthy(c.get("winner")),
                          "on": state == "in" and bool(has_ball) and str(t.get("id")) == has_ball})
        link = next((x.get("href") for x in ev.get("links") or [] if "summary" in (x.get("rel") or [])), "") or \
            f"https://www.espn.com/nfl/game/_/gameId/{ev.get('id')}"
        tv = next((n for b in comp.get("broadcasts") or [] for n in b.get("names") or []), "")
        games.append({"id": f"nfl:{ev.get('id')}", "state": state, "start": iso_ts(ev.get("date") or comp.get("date")),
                      "teams": teams, "clock": (kind.get("shortDetail") or "").replace(" - ", " · "),
                      "down": situation.get("downDistanceText") or situation.get("shortDownDistanceText") or "",
                      "tv": tv, "link": link})
    return nfl_order(games)


def nfl_order(games):
    """Games on now, then coming up (soonest first), then finished (latest first). The Seahawks' game comes first
    among the games on now, or among those on the same day."""
    rank = {"in": 0, "pre": 1, "post": 2}

    def key(g):
        ours = 0 if any(t["abbr"] == HOME_TEAM for t in g["teams"]) else 1
        day = datetime.fromtimestamp(g["start"]).toordinal() if g["start"] else 0
        if g["state"] == "in":
            return 0, 0, ours, g["start"]
        return (rank[g["state"]], day, ours, g["start"]) if g["state"] == "pre" else (2, -day, ours, -g["start"])
    return sorted(games, key=key)


# --------------------------------------------------------------------------- India's cricket

CRICKET_SCORE = re.compile(r"^(?P<runs>.*?)\s*\((?P<overs>[^)]*)\)\s*$")
SEASON_SUFFIX = re.compile(r"\s+\d{4}(?:/\d{2,4})?$")


def cricket_team(name, abbr, logo, score, winner, batting):
    raw = (score or "").strip()
    m = CRICKET_SCORE.match(raw)
    runs, overs = (m.group("runs").strip(), m.group("overs").strip()) if m else (raw, "")
    return {"name": name or abbr or "?", "abbr": abbr or "", "logo": small_logo(logo), "score": runs,
            "detail": overs, "winner": truthy(winner), "on": bool(batting)}


def header_matches(data, now=None):
    """India's men's internationals in ESPN's cricket header feed (the matches of the last day or two)."""
    now = now or time.time()
    out = []
    for lg in ((data.get("sports") or [{}])[0].get("leagues") or []):
        for ev in lg.get("events") or []:
            fmt = CRICKET_FORMATS.get(str((ev.get("class") or {}).get("internationalClassId")))
            cs = sorted(ev.get("competitors") or [], key=lambda c: c.get("order") or 0)
            if not fmt or len(cs) != 2 or INDIA not in [c.get("displayName") for c in cs]:
                continue
            full = ev.get("fullStatus") or {}
            batting = str(full.get("battingTeamId") or "")
            state = ev.get("status") if ev.get("status") in ("pre", "in", "post") else "pre"
            phase = (ev.get("summary") or "").strip()
            at_crease = state == "in" and not PAUSED.match(phase) and batting  # the dot only while play is on
            teams = [cricket_team(c.get("displayName"), c.get("abbreviation"), c.get("logo"), c.get("score"),
                                  c.get("winner"), at_crease and str(c.get("id")) == batting) for c in cs]
            summary = (full.get("longSummary") or "").strip()
            if state == "in" and not any(t["score"] for t in teams) and summary.startswith("Match scheduled"):
                state = "pre"  # ESPN calls a match "in" from the morning of its first day
            out.append({"id": f"cricket:{ev.get('id')}", "league": str(lg.get("id") or ""), "state": state,
                        "start": iso_ts(ev.get("date")), "end": iso_ts(ev.get("endDate")), "format": fmt,
                        "title": ev.get("title") or fmt,
                        "series": SEASON_SUFFIX.sub("", (ev.get("group") or {}).get("abbreviation") or lg.get("name") or ""),
                        "venue": ev.get("location") or "", "teams": teams, "summary": summary,
                        "session": (full.get("session") or "") if fmt == "Test" else "",
                        "phase": phase, "link": ev.get("link") or "", "seen": now})
    return out


def series_matches(data, now=None):
    """India's matches on one series' scoreboard (any day of the series, with ?dates=)."""
    now = now or time.time()
    lg = (data.get("leagues") or [{}])[0]
    league, series = str(lg.get("id") or ""), SEASON_SUFFIX.sub("", lg.get("name") or "")
    out = []
    for ev in data.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        fmt = CRICKET_FORMATS.get(str((comp.get("class") or {}).get("internationalClassId")))
        cs = sorted(comp.get("competitors") or [], key=lambda c: c.get("order") or 0)
        if not fmt or len(cs) != 2 or INDIA not in [(c.get("team") or {}).get("displayName") for c in cs]:
            continue
        status = comp.get("status") or ev.get("status") or {}
        kind = status.get("type") or {}
        state = kind.get("state") if kind.get("state") in ("pre", "in", "post") else "pre"
        teams = []
        for c in cs:
            t = c.get("team") or {}
            batting = state == "in" and any(x.get("isCurrent") == 1 and x.get("isBatting") for x in c.get("linescores") or [])
            teams.append(cricket_team(t.get("displayName"), t.get("abbreviation"), t.get("logo"), c.get("score"),
                                      c.get("winner"), batting))
        links = ev.get("links") or []
        link = next((x.get("href") for x in links if "live" in (x.get("rel") or []) or "summary" in (x.get("rel") or [])),
                    "") or next((x.get("href") for x in links if "event" in (x.get("rel") or [])), "")
        out.append({"id": f"cricket:{ev.get('id')}", "league": league, "state": state,
                    "start": iso_ts(ev.get("date") or comp.get("startDate")), "end": iso_ts(ev.get("endDate")),
                    "format": fmt, "title": comp.get("description") or ev.get("shortName") or fmt, "series": series,
                    "venue": (comp.get("venue") or {}).get("fullName") or "", "teams": teams,
                    "summary": (status.get("summary") or "").strip(),
                    "session": (status.get("session") or "") if fmt == "Test" and state == "in" else "",
                    "phase": (kind.get("description") or "") if state == "in" else "", "link": link, "seen": now})
    return out


def finished(m):
    """When a finished match ended, as near as is known."""
    return m.get("done") or m.get("end") or m["start"]


def remember(matches, m, now):
    """Store a match, keeping when it was first seen finished: ESPN's endDate is the scheduled last day, so a
    Test won on day four would otherwise be dated a day later."""
    prev = matches.get(m["id"]) or {}
    if m["state"] == "post":
        m["done"] = prev.get("done") if prev.get("state") == "post" and prev.get("done") else             min(x for x in (m.get("end"), now) if x) if prev.get("state") != "in" else now
    matches[m["id"]] = m


def india_shown(matches, now=None):
    """Up to CRICKET_SHOWN matches: on now, finished in the last day, coming up, then older results."""
    now = now or time.time()
    live = sorted((m for m in matches if m["state"] == "in"), key=lambda m: m["start"])
    done = sorted((m for m in matches if m["state"] == "post"), key=lambda m: -finished(m))
    recent = [m for m in done if now - finished(m) < 86400]
    soon = sorted((m for m in matches if m["state"] == "pre" and m["start"] > now - 6 * 3600), key=lambda m: m["start"])
    return (live + recent + soon[:2] + [m for m in done if m not in recent])[:CRICKET_SHOWN]


# --------------------------------------------------------------------------- fetching, in the background

class Scores:
    """Created once by the server; run() is its background thread and snapshot() is what pages draw."""

    def __init__(self, fetcher, state_path, log=None):
        self.fetcher, self.path = fetcher, state_path
        self.log = log or (lambda *args: None)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.nfl = None           # {"games", "label", "at"}
        self.cricket = None       # {"matches", "at"}
        self.next_at = {"nfl": 0.0, "cricket": 0.0}
        self.looked = 0.0
        self.state = self.load()  # {"matches": {id: match}, "series": {league: {...}}}

    # ---- remembered matches
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        return {"matches": dict(state.get("matches") or {}), "series": dict(state.get("series") or {})}

    def match(self, match_id):
        """The remembered copy of one of India's matches ("cricket:<id>"), or None."""
        with self.lock:
            m = self.state["matches"].get(match_id)
            return dict(m) if m else None

    def save(self):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f)
            os.replace(tmp, self.path)
        except OSError as exc:
            self.log("scores: couldn't save %s: %r", self.path, exc)

    # ---- what pages see
    def snapshot(self):
        """The scores as last fetched. Someone is looking, so games on now are refreshed sooner."""
        now = time.time()
        self.looked = now
        for kind, every in (("nfl", NFL_LIVE_EVERY), ("cricket", CRICKET_LIVE_EVERY)):
            data = getattr(self, kind)
            if data and busy(data["games" if kind == "nfl" else "matches"], now) and now - data["at"] > every:
                self.next_at[kind] = 0
                self.wake.set()
        return {"nfl": self.nfl, "cricket": self.cricket}

    # ---- the background thread
    def run(self):
        while True:
            now = time.time()
            for kind, refresh in (("nfl", self.refresh_nfl), ("cricket", self.refresh_cricket)):
                if now >= self.next_at[kind]:
                    try:
                        every = refresh()
                    except Exception as exc:
                        self.log("scores: %s failed: %r", kind, exc)
                        every = RETRY_EVERY
                    self.next_at[kind] = time.time() + every
            self.wake.clear()
            self.wake.wait(max(1.0, min(self.next_at.values()) - time.time()))

    def every(self, games, live_every):
        watched = time.time() - self.looked < WATCHED
        return live_every if watched and busy(games) else IDLE_EVERY

    def refresh_nfl(self):
        data = self.fetcher.json(NFL_URL)
        games = nfl_games(data)
        self.nfl = {"games": games, "label": nfl_week(data), "at": time.time()}
        return self.every(games, NFL_LIVE_EVERY)

    def refresh_cricket(self):
        now = time.time()
        found = header_matches(self.fetcher.json(CRICKET_URL), now)
        with self.lock:
            matches, series = self.state["matches"], self.state["series"]
            for m in found:
                remember(matches, m, now)
                if m["league"]:
                    series.setdefault(m["league"], {}).update(name=m["series"], seen=now)
            for league in list(series):
                try:
                    self.check_series(league, now, {m["id"] for m in found})
                except Exception as exc:
                    self.log("scores: series %s failed: %r", league, exc)
            self.prune(now)
            shown = india_shown(list(matches.values()), now)
            self.save()
        self.cricket = {"matches": shown, "at": time.time()}
        return self.every(shown, CRICKET_LIVE_EVERY)

    def check_series(self, league, now, fresh):
        """Every few hours, read the series' scoreboard: its calendar of match days, its current match, the next
        match day nobody has seen yet (India's next ODI is often not in the header feed until that day) and the
        last one (for the previous result). Matches the header feed just gave (`fresh`) keep its fuller wording."""
        info, matches = self.state["series"][league], self.state["matches"]
        stale_live = any(m["league"] == league and m["state"] == "in" and now - m.get("seen", 0) > 2 * 3600
                         for m in matches.values())
        if now - info.get("checked", 0) < SERIES_EVERY and not stale_live:
            return
        info["checked"] = now
        data = self.fetcher.json(SERIES_URL.format(league=league))
        info["calendar"] = [d[:10] for d in ((data.get("leagues") or [{}])[0].get("calendar") or [])
                            if isinstance(d, str)]

        def take(data):
            for m in series_matches(data, now):
                if m["id"] not in fresh:
                    remember(matches, m, now)
        take(data)
        today = datetime.fromtimestamp(now, timezone.utc).date()
        days = []
        for text in info["calendar"]:
            try:
                days.append(datetime.strptime(text, "%Y-%m-%d").date())
            except ValueError:
                pass
        days.sort()

        def known():
            return [m for m in matches.values() if m["league"] == league and m["start"]]

        def covered(day):
            return any((datetime.fromtimestamp(m["start"], timezone.utc).date() - timedelta(days=1)) <= day <=
                       datetime.fromtimestamp(m.get("end") or m["start"], timezone.utc).date() for m in known())

        def look_up(day):
            take(self.fetcher.json(SERIES_URL.format(league=league) + "?dates=" + day.strftime("%Y%m%d")))
        if not any(m["state"] == "pre" and m["start"] > now for m in known()):
            day = next((d for d in days if today < d <= today + timedelta(days=45) and not covered(d)), None)
            if day:
                look_up(day)
        if not any(m["state"] == "post" for m in known()):
            day = next((d for d in reversed(days) if today - timedelta(days=REMEMBER_DAYS) <= d < today and not covered(d)),
                       None)
            if day:
                look_up(day)

    def prune(self, now):
        old = now - REMEMBER_DAYS * 86400
        matches = self.state["matches"]
        for key in [k for k, m in matches.items() if finished(m) < old]:
            del matches[key]
        today = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
        for league in [k for k, s in self.state["series"].items()
                       if s.get("seen", 0) < old and not any(d >= today for d in s.get("calendar") or [])]:
            del self.state["series"][league]


PAUSED = re.compile(r"^(stumps|lunch|tea|drinks|innings break|dinner|rain|bad light|match delayed|delayed|"
                    r"play suspended|abandoned)", re.I)


def playing(g):
    """Play is going on: the game is on and (in cricket) not at stumps, lunch or tea."""
    return g["state"] == "in" and not PAUSED.match(g.get("phase") or "")


def busy(games, now=None):
    """Play is going on, or a game starts soon (or should have started a little while ago)."""
    now = now or time.time()
    return any(playing(g) or (g["state"] == "pre" and -3 * 3600 < g["start"] - now < SOON) for g in games)


# --------------------------------------------------------------------------- drawing the cards

def day_label(ts, now):
    when, today = datetime.fromtimestamp(ts), datetime.fromtimestamp(now).date()
    days = (when.date() - today).days
    if days == 0:
        return "Today"
    if days == 1:
        return "Tomorrow"
    if days == -1:
        return "Yesterday"
    return when.strftime("%a") if -6 <= days <= 6 else when.strftime("%b %d").replace(" 0", " ")


def clock_label(ts):
    return datetime.fromtimestamp(ts).strftime("%I:%M %p").lstrip("0")


def team_line(t, state):
    lost = state == "post" and not t["winner"]
    cls = "mgt" + (" lost" if lost else "") + (" on" if t["on"] else "")
    logo = f'<img src="{esc(t["logo"])}" alt="" loading="lazy" width="22" height="22">' if t["logo"] else '<i></i>'
    return logo, cls


def nfl_game_html(g, now):
    rows = []
    for t in g["teams"]:
        logo, cls = team_line(t, g["state"])
        record = f'<small>{esc(t["detail"])}</small>' if t["detail"] else ""
        rows.append(f'<span class="{cls}">{logo}<span class="tn">{esc(t["name"])}</span>{record}'
                    f'<b class="sc">{esc(t["score"])}</b></span>')
    if g["state"] == "in":
        status = f'<span class="st">{esc(g["clock"] or "Live")}</span>' + (f'<small>{esc(g["down"])}</small>' if g["down"] else "")
    elif g["state"] == "post":
        status = f'<span class="st">{esc(g["clock"] or "Final")}</span><small>{esc(day_label(g["start"], now))}</small>'
    else:
        tv = f' · {esc(g["tv"])}' if g["tv"] else ""
        status = (f'<span class="st">{esc(clock_label(g["start"]))}</span>'
                  f'<small>{esc(day_label(g["start"], now))}{tv}</small>')
    return (f'<a class="mg {g["state"]}" href="{esc(g["link"])}" data-id="{esc(g["id"])}" rel="noopener noreferrer">'
            f'{"".join(rows)}<span class="mgs">{status}</span></a>')


def cricket_status(m, now):
    if m["state"] == "in":
        phase = m["phase"] if m["phase"] and m["phase"].lower() != "live" else ""
        text = " · ".join(x for x in (m["session"], phase) if x)
        return f'<span class="st{" now" if playing(m) else ""}">{esc(text or "Live")}</span>'
    if m["state"] == "post":
        return f'<span class="st">{esc(day_label(finished(m), now))}</span>'
    return f'<span class="st">{esc(day_label(m["start"], now))} {esc(clock_label(m["start"]))}</span>'


def scorecard_href(m):
    """News Lite's own scorecard page for the match (lite/scorecard.py), else ESPN's."""
    event = m["id"].partition(":")[2]
    if event.isdigit() and str(m.get("league") or "").isdigit():
        return f'/cricket/{m["league"]}/{event}'
    return m.get("link") or INDIA_FIXTURES


def cricket_match_html(m, now):
    rows = []
    for t in m["teams"]:
        logo, cls = team_line(t, m["state"])
        overs = f'<small>({esc(t["detail"])})</small>' if t["detail"] else ""
        score = t["score"] or ("Yet to bat" if m["state"] == "in" else "")
        name = (f'<span class="full">{esc(t["name"])}</span><span class="ab">{esc(t["abbr"])}</span>'
                if t["abbr"] and t["abbr"] != t["name"] else esc(t["name"]))
        rows.append(f'<span class="{cls}">{logo}<span class="tn">{name}</span>{overs}'
                    f'<b class="sc{" yet" if not t["score"] else ""}">{esc(score)}</b></span>')
    note = m["summary"] if m["state"] != "pre" else " · ".join(x for x in (m["venue"],) if x)
    title = " · ".join(x for x in (m["title"], m["series"]) if x)
    return (f'<a class="mk {m["state"]}" href="{esc(scorecard_href(m))}" data-id="{esc(m["id"])}">'
            f'<span class="mkh"><span class="mkt">{esc(title)}</span>{cricket_status(m, now)}</span>'
            f'{"".join(rows)}{f"<span class=mks>{esc(note)}</span>" if note else ""}</a>')


def paged(items, size):
    pages = [items[i:i + size] for i in range(0, len(items), size)] or [[]]
    body = "".join(f'<div class="mpage">{"".join(page)}</div>' for page in pages)
    foot = ""
    if len(pages) > 1:
        dots = "".join(f'<button type="button" aria-label="Page {i + 1}"{" class=on" if i == 0 else ""}></button>'
                       for i in range(len(pages)))
        foot = (f'<div class="mfoot"><span class="mdots">{dots}</span>'
                '<button type="button" class="mmore">More ›</button></div>')
    return f'<div class="mpages">{body}</div>{foot}'


def poll_every(games, now):
    """How often the page asks for new scores: often while a game is on, now and then when one starts soon."""
    if any(playing(g) for g in games):
        return 30
    if any(g["state"] == "in" or g["state"] == "pre" and g["start"] - now < 6 * 3600 for g in games):
        return 180
    return 0


def card(kind, icon, title, sub, games, body, now, more_href, more_text):
    live = any(playing(g) for g in games)
    every = poll_every(games, now)
    badge = '<span class="mlive">LIVE</span>' if live else ""
    return (f'<section class="mc mlist mscore" data-scores="{kind}"{f" data-poll={every}" if every else ""}>'
            f'<h2 class="mh"><span aria-hidden="true">{icon}</span>{esc(title)}'
            f'{f"<small>{esc(sub)}</small>" if sub else ""}{badge}</h2>{body}'
            f'<a class="mnote" href="{more_href}" rel="noopener noreferrer">{more_text}</a></section>')


def nfl_card(snapshot, now=None):
    now = now or time.time()
    nfl = (snapshot or {}).get("nfl")
    if not nfl or not nfl["games"]:
        return ""
    games = nfl["games"]
    rows = [nfl_game_html(g, now) for g in games]
    return card("nfl", "🏈", "NFL", nfl.get("label"), games, paged(rows, NFL_PAGE), now, NFL_SCORES,
                "All scores on ESPN ›")


def cricket_card(snapshot, now=None):
    now = now or time.time()
    cricket = (snapshot or {}).get("cricket")
    if cricket is None:
        return ""
    matches = cricket["matches"]
    if matches:
        body = paged([cricket_match_html(m, now) for m in matches], CRICKET_PAGE)
    else:
        body = '<p class="mempty">No India match on right now.</p>'
    return card("cricket", "🏏", "India cricket", "Tests, ODIs, T20Is", matches, body, now, INDIA_FIXTURES,
                "India’s fixtures on ESPN ›")


def is_live(card_html):
    return 'class="mlive"' in card_html


def fragment(snapshot):
    """What /scores answers: just the two cards, for the page to swap in."""
    return nfl_card(snapshot) + cricket_card(snapshot)


SCORES_CSS = """<style>
.mscore .mh small{margin-left:2px;color:var(--muted);font-size:13px;font-weight:600}
.mlive{margin-left:auto;padding:2px 7px;border-radius:4px;background:#d93025;color:#fff;font-size:11px;font-weight:700;
 letter-spacing:.04em}
.mscore .mpage{gap:0}
.mscore{container-type:inline-size}
.mg{display:grid;grid-template-columns:minmax(0,1fr) 90px;column-gap:10px;align-items:center;padding:6px 0;
 border-bottom:1px solid var(--line);color:var(--fg)}
.mg:last-child,.mk:last-child{border-bottom:0}
.mgt{grid-column:1;display:flex;align-items:center;gap:9px;min-width:0;height:25px}
.mgt img,.mgt i{flex:none;width:22px;height:22px;object-fit:contain}
.mgt .tn{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:15.5px;font-weight:600}
.mgt small{flex:none;color:var(--muted);font-size:12.5px}
.mgt .sc{flex:none;margin-left:auto;min-width:26px;text-align:right;font-size:17px;font-variant-numeric:tabular-nums}
.mgt .sc:empty{display:none}
.mk .tn .ab{display:none}
@container (max-width:360px){.mk .tn .full{display:none}.mk .tn .ab{display:inline}}
.mgt.lost .tn,.mgt.lost .sc{color:var(--muted);font-weight:500}
.mgt.on .tn::after{content:"";display:inline-block;width:6px;height:6px;margin:0 0 2px 6px;border-radius:50%;background:#d93025}
.mgs{grid-column:2;grid-row:1/3;display:flex;flex-direction:column;gap:2px;padding-left:10px;border-left:1px solid var(--line);
 color:var(--muted);font-size:12.5px;line-height:1.3}
.mgs .st{color:var(--fg);font-size:14px;font-weight:600}
.mg.in .st,.mk.in .st.now{color:#d93025;font-weight:700}
@media (prefers-color-scheme:dark){.mlive{background:#c5221f}.mg.in .st,.mk.in .st.now,.mgt.on .tn::after{color:#f28b82}
 .mgt.on .tn::after{background:#f28b82}}
.mk{display:flex;flex-direction:column;gap:2px;padding:8px 0;border-bottom:1px solid var(--line);color:var(--fg)}
.mkh{display:flex;align-items:baseline;gap:10px;margin-bottom:3px;color:var(--muted);font-size:12.5px}
.mkt{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mkh .st{flex:none;color:var(--fg);font-weight:600}
.mk .mgt .sc{font-size:16px}
.mk .mgt small{margin-left:auto}
.mk .mgt small+.sc{margin-left:6px}
.mk .sc.yet{color:var(--muted);font-size:13px;font-weight:500}
.mks{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;margin-top:2px;font-size:13.5px;
 color:var(--muted)}
.mk.in .mks{color:var(--fg);font-weight:600}
.mempty{margin:8px 18px;color:var(--muted)}
.mscore a.mnote:hover{text-decoration:underline}
a.mg:hover .tn,a.mk:hover .mkt{text-decoration:underline;text-underline-offset:3px}
</style>"""

# While a game is on, ask /scores for new cards every 30 s (every 3 minutes when one starts soon), only while
# the page is on screen. A game whose score changed is swapped in place, so the card stays on the same page; a
# card whose games changed is replaced.
SCORES_JS = """<script>(function(){
var busy=false;
function poll(){var on=document.querySelector('.mscore[data-poll]');
 if(busy||!on||document.visibilityState!=='visible')return;busy=true;
 fetch('/scores',{credentials:'same-origin',cache:'no-store'}).then(function(r){return r.ok?r.text():''}).then(function(t){
  if(!t)return;var tp=document.createElement('template');tp.innerHTML=t;
  tp.content.querySelectorAll('.mscore').forEach(function(nc){
   var oc=document.querySelector('.mscore[data-scores="'+nc.dataset.scores+'"]');if(!oc)return;
   var olds=oc.querySelectorAll('[data-id]'),news=nc.querySelectorAll('[data-id]');
   var same=olds.length===news.length&&[].every.call(olds,function(o,i){return o.dataset.id===news[i].dataset.id});
   if(!same){oc.replaceWith(nc);return}
   news.forEach(function(n,i){var o=olds[i];if(o.innerHTML!==n.innerHTML||o.className!==n.className){
    o.className=n.className;o.innerHTML=n.innerHTML;o.href=n.href}});
   oc.querySelector('.mh').innerHTML=nc.querySelector('.mh').innerHTML;
   if(nc.dataset.poll)oc.dataset.poll=nc.dataset.poll;else delete oc.dataset.poll});
 }).catch(function(){}).then(function(){busy=false;schedule()});
}
var timer;function schedule(){clearTimeout(timer);var on=document.querySelector('.mscore[data-poll]');
 if(on)timer=setTimeout(poll,Math.min.apply(null,[].map.call(document.querySelectorAll('.mscore[data-poll]'),
  function(c){return +c.dataset.poll||180}))*1000)}
document.addEventListener('visibilitychange',function(){if(document.visibilityState==='visible')poll()});
addEventListener('pageshow',function(e){if(e.persisted)poll()});
schedule();
})()</script>"""
