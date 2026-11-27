"""A lite cricket scorecard at /cricket/<series id>/<match id>, from ESPN's match summary JSON (the same data
ESPN's own scorecard page is built from), without its ads, video and betting boxes.

- The score of each side and the state of play (and, while play is on, the batters in, the bowler and the
  last few balls);
- every innings: batting (with how each batter got out), extras, total, who didn't bat, fall of wickets and
  bowling, newest innings first and open, the others folded;
- the latest commentary, and the match notes (toss, player of the match, close of play each day, umpires).

While play is on the page fetches itself every 30 s and swaps in the new scorecard, keeping folded innings
folded.
"""

import html
import re
from datetime import datetime

SUMMARY_URL = "https://site.web.api.espn.com/apis/site/v2/sports/cricket/{league}/summary?event={event}"
COMMENTARY_SHOWN = 12

esc = html.escape
TAG = re.compile(r"<[^>]+>")


def text(value):
    """ESPN's text (with <b>, <br> and entities) as plain text."""
    return html.unescape(TAG.sub(" ", str(value or ""))).replace("\xa0", " ").strip()


def stats(obj):
    """{name: displayValue} from an ESPN statistics block."""
    out = {}
    for cat in ((obj or {}).get("statistics") or {}).get("categories") or []:
        for s in cat.get("stats") or []:
            out[s.get("name")] = str(s.get("displayValue") if s.get("displayValue") is not None else s.get("value") or "")
    return out


def num(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def overs_text(value):
    """121.0 -> "121", 84.6 -> "84.6"."""
    v = num(value, None)
    if v is None:
        return str(value or "")
    return str(int(v)) if v == int(v) else f"{v:g}"


def player_period(player, period):
    """A player's line for one innings (period = the match's innings number)."""
    for inn in player.get("linescores") or []:
        if inn.get("period") == period:
            for line in inn.get("linescores") or []:
                if line.get("statistics"):
                    return line
    return None


# --------------------------------------------------------------------------- reading the summary

def build(data):
    header = data.get("header") or {}
    comp = (header.get("competitions") or [{}])[0]
    status = comp.get("status") or {}
    kind = status.get("type") or {}
    state = kind.get("state") if kind.get("state") in ("pre", "in", "post") else "pre"
    teams = {}
    for c in sorted(comp.get("competitors") or [], key=lambda c: c.get("order") or 0):
        t = c.get("team") or {}
        teams[str(c.get("id") or t.get("id"))] = {
            "id": str(c.get("id") or t.get("id")), "name": t.get("displayName") or t.get("name") or "?",
            "abbr": t.get("abbreviation") or "", "logo": (t.get("logos") or [{}])[0].get("href") or t.get("logo") or "",
            "score": c.get("score") or "", "winner": c.get("winner") is True or str(c.get("winner")).lower() == "true",
            "lines": c.get("linescores") or []}
    rosters = {str((r.get("team") or {}).get("id")): r.get("roster") or [] for r in data.get("rosters") or []}

    innings = []
    for team in teams.values():
        count = 0
        for line in sorted(team["lines"], key=lambda x: x.get("period") or 0):
            if not line.get("isBatting"):
                continue
            count += 1
            innings.append(read_innings(line, team, count, teams, rosters))
    innings.sort(key=lambda i: i["period"])
    limited = bool(comp.get("limitedOvers"))
    if limited:
        for inn in innings:
            inn["label"] = inn["team"]["name"] if inn["number"] == 1 else f'{inn["team"]["name"]} · Super over'

    commentary = sorted((comp.get("commentaries") or {}).values(), key=lambda c: c.get("sequence") or 0)
    potm = [a.get("athlete", {}).get("displayName") for a in status.get("featuredAthletes") or []
            if a.get("name") == "playerOfTheMatch" and a.get("athlete")]
    notes = {}
    for n in data.get("notes") or []:
        notes.setdefault(n.get("type"), []).append(text(n.get("text")))
    officials = [(o.get("position") or {}).get("displayName", "").title() + ": " + (o.get("displayName") or "")
                 for o in (data.get("gameInfo") or {}).get("officials") or [] if o.get("displayName")]
    link = next((x.get("href") for x in header.get("links") or [] if x.get("href", "").startswith("http")), "")
    return {"name": header.get("name") or " v ".join(t["name"] for t in teams.values()),
            "description": header.get("description") or "", "state": state,
            "phase": kind.get("description") or "", "session": status.get("session") or "",
            "summary": text(status.get("summary")), "teams": list(teams.values()), "innings": innings,
            "commentary": commentary, "potm": [p for p in potm if p], "notes": notes, "officials": officials,
            "venue": ((data.get("gameInfo") or {}).get("venue") or {}).get("fullName") or "",
            "start": comp.get("date") or "", "link": link, "limited": limited}


def read_innings(line, team, count, teams, rosters):
    period = line.get("period")
    st = stats(line)
    other = next((t for t in teams.values() if t["id"] != team["id"]), None)
    batting, did_not = [], []
    for p in rosters.get(team["id"]) or []:
        athlete = p.get("athlete") or {}
        name = athlete.get("displayName") or athlete.get("name") or "?"
        if p.get("captain"):
            name += " (c)"
        mine = player_period(p, period)
        s = stats(mine) if mine else {}
        if s.get("batted") != "1":
            if p.get("starter", True):
                did_not.append(name)
            continue
        bat = ((mine or {}).get("statistics") or {}).get("batting") or (mine or {}).get("batting") or {}
        out = bat.get("outDetails") or {}
        if s.get("outs") == "1":
            how = text(out.get("shortText")) or "out"
        elif s.get("retiredDescription"):
            how = s["retiredDescription"]
        else:
            how = "not out"
        batting.append({"name": name, "how": how, "in": how == "not out", "runs": s.get("runs", ""),
                        "balls": s.get("ballsFaced", ""), "fours": s.get("fours", ""), "sixes": s.get("sixes", ""),
                        "sr": s.get("strikeRate", ""), "order": num(s.get("battingPosition"), 99)})
    batting.sort(key=lambda b: b["order"])
    bowling = []
    for p in rosters.get(other["id"] if other else "") or []:
        mine = player_period(p, period)
        s = stats(mine) if mine else {}
        if num(s.get("balls")) <= 0 and num(s.get("overs")) <= 0:
            continue
        athlete = p.get("athlete") or {}
        bowling.append({"name": athlete.get("displayName") or athlete.get("name") or "?", "overs": s.get("overs", ""),
                        "maidens": s.get("maidens", ""), "runs": s.get("conceded", ""), "wickets": s.get("wickets", ""),
                        "econ": s.get("economyRate", ""), "wides": s.get("wides", "0"), "noballs": s.get("noballs", "0"),
                        "order": num(s.get("bowlingPosition"), 99)})
    bowling.sort(key=lambda b: b["order"])
    extras = [(k, st.get(key)) for k, key in (("b", "byes"), ("lb", "legbyes"), ("w", "wides"), ("nb", "noballs"),
                                               ("pen", "penalties")) if num(st.get(key)) > 0]
    fow = [f'{f.get("runs")}-{f.get("wicketNumber")} ({(f.get("athlete") or {}).get("displayName") or "?"}, '
           f'{overs_text(f.get("wicketOver"))} ov)' for f in line.get("fow") or []]
    ordinal = {1: "1st", 2: "2nd", 3: "3rd"}.get(count, f"{count}th")
    return {"period": period, "number": count, "team": team, "label": f'{team["name"]} · {ordinal} innings',
            "score": re.sub(r"\s*\([^)]*\)\s*$", "", line.get("score") or "") or f'{line.get("runs", 0)}/{line.get("wickets", 0)}',
            "description": line.get("description") or "", "overs": overs_text(line.get("overs") or st.get("overs")),
            "rate": st.get("runRate", ""), "extras": st.get("extras", ""), "extras_detail": extras,
            "batting": batting, "did_not": did_not, "fow": fow, "bowling": bowling,
            "current": bool(line.get("isCurrent")), "target": num(line.get("target")) or None,
            "follow_on": bool(line.get("followOn")), "other": other}


# --------------------------------------------------------------------------- drawing it

BALL = re.compile(r",\s*(?P<what>[^,]+)$")


def ball_label(c):
    """ "no run" -> 0, "FOUR runs" -> 4, "OUT" -> W, "1 wide" -> 1wd, "2 leg byes" -> 2lb."""
    if (c.get("dismissal") or {}).get("dismissal"):
        return "W", "w"
    m = BALL.search(c.get("shortText") or "")
    what = (m.group("what") if m else "").lower()
    if what.startswith("out"):
        return "W", "w"
    if "no run" in what:
        return "0", "dot"
    n = re.match(r"(\d+|four|six)", what)
    runs = {"four": "4", "six": "6"}.get(n.group(1), n.group(1)) if n else str(c.get("scoreValue") or 0)
    for word, short in (("wide", "wd"), ("no ball", "nb"), ("leg bye", "lb"), ("bye", "b")):
        if word in what:
            return runs + short, "x"
    return runs, "b4" if runs == "4" else "b6" if runs == "6" else ""


def live_html(m):
    """Batters in, the bowler and the last balls, from the newest commentary."""
    if m["state"] != "in" or not m["commentary"]:
        return ""
    last = m["commentary"][-1]
    rows = []
    for key in ("batsman", "otherBatsman"):
        b = last.get(key) or {}
        name = (b.get("athlete") or {}).get("displayName")
        if name and not (key == "batsman" and (last.get("dismissal") or {}).get("dismissal")):
            rows.append(f'<tr><td>{esc(name)}{" *" if key == "batsman" else ""}</td>'
                        f'<td class="n"><b>{esc(str(b.get("totalRuns", "")))}</b></td><td class="n">{esc(str(b.get("faced", "")))}</td>'
                        f'<td class="n">{esc(str(b.get("fours", "")))}</td><td class="n">{esc(str(b.get("sixes", "")))}</td></tr>')
    bowler = last.get("bowler") or {}
    bname = (bowler.get("athlete") or {}).get("displayName")
    bline = (f'<p class="bowl"><span>Bowling</span> <b>{esc(bname)}</b> {esc(overs_text(bowler.get("overs")))}-'
             f'{esc(str(bowler.get("maidens", 0)))}-{esc(str(bowler.get("conceded", 0)))}-{esc(str(bowler.get("wickets", 0)))}</p>'
             if bname else "")
    balls = []
    for c in m["commentary"][-12:]:
        label, cls = ball_label(c)
        over = (c.get("over") or {}).get("overs")
        balls.append(f'<span class="ball {cls}" title="{esc(overs_text(over))}">{esc(label)}</span>')
    table = (f'<table class="sct"><thead><tr><th>Batter</th><th class="n">R</th><th class="n">B</th><th class="n">4s</th>'
             f'<th class="n">6s</th></tr></thead><tbody>{"".join(rows)}</tbody></table>' if rows else "")
    return (f'<section class="sclive"><h2>At the crease</h2>{table}{bline}'
            f'<p class="balls"><span>Last balls</span>{"".join(balls)}</p></section>')


def innings_html(inn, m, open_):
    bat_rows = "".join(
        f'<tr{" class=in" if b["in"] and inn["current"] else ""}><td><span class="pn">{esc(b["name"])}'
        f'{" *" if b["in"] else ""}</span><small>{esc(b["how"])}</small></td><td class="n"><b>{esc(b["runs"])}</b></td>'
        f'<td class="n">{esc(b["balls"])}</td><td class="n">{esc(b["fours"])}</td><td class="n">{esc(b["sixes"])}</td>'
        f'<td class="n sr">{esc(b["sr"])}</td></tr>' for b in inn["batting"])
    extras = ", ".join(f"{k} {v}" for k, v in inn["extras_detail"])
    described = inn["description"] if inn["description"] not in ("declared",) else ""  # "720/9d" says it already
    total_note = ", ".join(x for x in (described, f'{inn["overs"]} ov' if inn["overs"] else "",
                                       f'RR {inn["rate"]}' if inn["rate"] and inn["rate"] != "-" else "") if x)
    more = [f'<tr class="tot"><td>Extras <small>{esc(extras)}</small></td><td class="n"><b>{esc(inn["extras"] or "0")}</b></td>'
            f'<td colspan="4"></td></tr>',
            f'<tr class="tot"><td><b>Total</b> <small>{esc(total_note)}</small></td><td class="n" colspan="5">'
            f'<b>{esc(inn["score"])}</b></td></tr>']
    dnb = ""
    if inn["did_not"]:
        label = "Yet to bat" if inn["current"] and m["state"] == "in" else "Did not bat"
        dnb = f'<p class="dnb"><b>{label}:</b> {esc(", ".join(inn["did_not"]))}</p>'
    fow = f'<p class="fow"><b>Fall of wickets:</b> {esc(", ".join(inn["fow"]))}</p>' if inn["fow"] else ""
    bowl_rows = "".join(
        f'<tr><td><span class="pn">{esc(b["name"])}</span>'
        f'{"<small>" + esc(", ".join(x for x in (b["wides"] + " wd" if num(b["wides"]) else "", b["noballs"] + " nb" if num(b["noballs"]) else "") if x)) + "</small>" if num(b["wides"]) or num(b["noballs"]) else ""}</td>'
        f'<td class="n">{esc(b["overs"])}</td><td class="n">{esc(b["maidens"])}</td><td class="n">{esc(b["runs"])}</td>'
        f'<td class="n"><b>{esc(b["wickets"])}</b></td><td class="n sr">{esc(b["econ"])}</td></tr>' for b in inn["bowling"])
    bowling = (f'<table class="sct"><thead><tr><th>Bowler</th><th class="n">O</th><th class="n">M</th><th class="n">R</th>'
               f'<th class="n">W</th><th class="n sr">Econ</th></tr></thead><tbody>{bowl_rows}</tbody></table>'
               if bowl_rows else "")
    key = f'inn{inn["period"]}'
    return (f'<details class="inn" data-k="{key}"{" open" if open_ else ""}><summary><span>{esc(inn["label"])}</span>'
            f'<b>{esc(inn["score"])}</b><small>{esc(inn["overs"] + " ov" if inn["overs"] else "")}</small></summary>'
            f'<table class="sct"><thead><tr><th>Batter</th><th class="n">R</th><th class="n">B</th><th class="n">4s</th>'
            f'<th class="n">6s</th><th class="n sr">SR</th></tr></thead><tbody>{bat_rows}{"".join(more)}</tbody></table>'
            f'{dnb}{fow}{bowling}</details>')


def commentary_html(m):
    items = []
    for c in reversed(m["commentary"][-COMMENTARY_SHOWN:]):
        label, cls = ball_label(c)
        over = overs_text((c.get("over") or {}).get("overs"))
        body = text(c.get("text"))
        pre = text(c.get("preText"))
        items.append(f'<li><span class="ov">{esc(over)}</span><span class="ball {cls}">{esc(label)}</span>'
                     f'<span class="ct">{"<small class=pre>" + esc(pre) + "</small>" if pre else ""}'
                     f'<b>{esc(c.get("shortText") or "")}</b>{" " + esc(body) if body else ""}</span></li>')
    if not items:
        return ""
    return f'<details class="inn" data-k="comm" open><summary><span>Commentary</span></summary><ol class="comm">{"".join(items)}</ol></details>'


def notes_html(m):
    rows = []
    if m["potm"]:
        rows.append(("Player of the match", ", ".join(m["potm"])))
    for kind, label in (("toss", "Toss"), ("seriesnote", "Series"), ("points", "Points"), ("matchdays", "Match days"),
                        ("hoursofplay", "Hours of play")):
        for value in m["notes"].get(kind) or []:
            rows.append((label, value))
    if m["venue"]:
        rows.append(("Venue", m["venue"]))
    for value in m["officials"]:
        label, _, who = value.partition(": ")
        rows.append((label or "Official", who))
    for value in m["notes"].get("closeofplay") or []:
        rows.append(("Close of play", value))
    if not rows:
        return ""
    body = "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in rows)
    return f'<details class="inn" data-k="info"><summary><span>Match info</span></summary><table class="info">{body}</table></details>'


def status_text(m):
    if m["state"] == "in":
        phase = m["phase"] if m["phase"] and m["phase"].lower() not in ("live", "in progress") else "Live"
        return " · ".join(x for x in (m["session"], phase) if x)
    if m["state"] == "post":
        return "Result"
    try:
        when = datetime.fromisoformat(m["start"].replace("Z", "+00:00")).astimezone()
        return when.strftime("%a, %b %d · %I:%M %p").replace(" 0", " ")
    except ValueError:
        return "Coming up"


def render(data, page_html, known=None):
    """The page for one match. `known`: the home page's copy of the match (its fuller summary line)."""
    m = build(data)
    summary = (known or {}).get("summary") or m["summary"]
    playing = m["state"] == "in" and not re.match(r"(stumps|lunch|tea|drinks|innings break|rain|bad light)",
                                                   m["phase"] or "", re.I)
    decided = m["state"] == "post" and any(t["winner"] for t in m["teams"])
    rows = []
    for t in m["teams"]:
        logo = f'<img src="{esc(t["logo"])}" alt="" width="28" height="28">' if t["logo"] else ""
        rows.append(f'<div class="st{" lost" if decided and not t["winner"] else ""}">{logo}'
                    f'<span class="tn">{esc(t["name"])}</span><b>{esc(t["score"]) or "–"}</b></div>')
    teams = "".join(rows)
    innings = sorted(m["innings"], key=lambda i: -i["period"])
    cards = "".join(innings_html(inn, m, i == 0) for i, inn in enumerate(innings))
    source = (f'<p class="src">Scores from ESPN · <a href="{esc(m["link"])}" rel="noopener noreferrer">ESPN’s page ↗</a></p>'
              if m["link"] else '<p class="src">Scores from ESPN</p>')
    body = (f'<div id="sc"{" data-live=1" if playing else ""}><header class="schead">'
            f'<p class="scdesc">{esc(m["description"])}</p><h1>{esc(m["name"])}</h1>'
            f'<p class="scstate{" now" if playing else ""}">{esc(status_text(m))}</p>{teams}'
            f'{"<p class=scsum>" + esc(summary) + "</p>" if summary else ""}</header>'
            f'{live_html(m)}{cards}{commentary_html(m)}{notes_html(m)}{source}</div>')
    return page_html(None, f'{m["name"]} · Scorecard', SCORECARD_CSS + body + SCORECARD_JS, back=True, back_to="/")


SCORECARD_CSS = """<style>
#sc{max-width:760px;margin:0 auto;padding-bottom:32px}
.schead{padding:14px 0 6px}
.scdesc{margin:0;color:var(--muted);font-size:13.5px}
.schead h1{margin:4px 0 2px;font-size:24px;line-height:1.25}
.scstate{margin:0 0 10px;font-weight:600;color:var(--muted)}
.scstate.now{color:#d93025}
.schead .st{display:flex;align-items:center;gap:10px;padding:7px 0;font-size:18px}
.schead .st img{width:28px;height:28px;object-fit:contain}
.schead .st .tn{flex:1;font-weight:600}
.schead .st b{font-variant-numeric:tabular-nums}
.schead .st.lost{color:var(--muted)}
.scsum{margin:8px 0 0;font-weight:600}
.sclive{margin:14px 0;padding:12px 14px;border-radius:12px;background:var(--card)}
.sclive h2{margin:0 0 6px;font-size:15px}
.bowl,.balls{margin:8px 0 0;font-size:14.5px}
.bowl span,.balls>span:first-child{color:var(--muted);margin-right:6px}
.balls{display:flex;flex-wrap:wrap;align-items:center;gap:5px}
.ball{display:inline-flex;align-items:center;justify-content:center;min-width:26px;height:26px;padding:0 5px;border-radius:13px;
 background:var(--bg);border:1px solid var(--line);font-size:12.5px;font-weight:700;font-variant-numeric:tabular-nums}
.ball.dot{color:var(--muted);font-weight:500}
.ball.b4{background:#1a73e8;border-color:#1a73e8;color:#fff}
.ball.b6{background:#7b1fa2;border-color:#7b1fa2;color:#fff}
.ball.w{background:#d93025;border-color:#d93025;color:#fff}
.ball.x{color:#b06000}
.inn{margin:12px 0;border:1px solid var(--line);border-radius:12px;overflow:hidden}
.inn>summary{display:flex;align-items:baseline;gap:8px;padding:12px 14px;cursor:pointer;list-style:none;background:var(--card);
 font-weight:600}
.inn>summary::-webkit-details-marker{display:none}
.inn>summary span{flex:1}
.inn>summary::after{content:"▾";color:var(--muted);transition:transform .15s}
.inn:not([open])>summary::after{transform:rotate(-90deg)}
.inn>summary small{color:var(--muted);font-weight:500}
.sct{width:100%;border-collapse:collapse;font-size:14.5px}
.sct th{padding:8px 6px;color:var(--muted);font-size:12.5px;font-weight:600;text-align:left;border-bottom:1px solid var(--line)}
.sct td{padding:7px 6px;border-bottom:1px solid var(--line);vertical-align:top}
.sct th:first-child,.sct td:first-child{padding-left:14px}
.sct th:last-child,.sct td:last-child{padding-right:14px}
.sct .n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.sct .pn{display:block;font-weight:600}
.sct small{display:block;color:var(--muted);font-size:12.5px;line-height:1.35}
.sct tr.in .pn{color:#d93025}
.sct tr.tot td{background:var(--card)}
.sct tr.tot small{display:inline}
.sclive .sct td:first-child,.sclive .sct th:first-child{padding-left:0}
.sclive .sct td:last-child,.sclive .sct th:last-child{padding-right:0}
.dnb,.fow{margin:0;padding:10px 14px;border-bottom:1px solid var(--line);font-size:13.5px;line-height:1.45}
.dnb b,.fow b{font-weight:600}
@media (max-width:420px){.sct .sr{display:none}}
.comm{list-style:none;margin:0;padding:0}
.comm li{display:flex;gap:10px;align-items:flex-start;padding:10px 14px;border-bottom:1px solid var(--line);font-size:14.5px;line-height:1.45}
.comm li:last-child{border-bottom:0}
.comm .ov{flex:none;width:38px;color:var(--muted);font-variant-numeric:tabular-nums;padding-top:3px}
.comm .ball{flex:none}
.comm .ct b{display:block}
.comm .ct small.pre{display:block;margin-bottom:3px;color:var(--muted);font-style:italic}
.info{width:100%;border-collapse:collapse;font-size:14px}
.info th{width:34%;padding:8px 8px 8px 14px;color:var(--muted);font-weight:600;text-align:left;vertical-align:top}
.info td{padding:8px 14px 8px 0}
.info tr+tr th,.info tr+tr td{border-top:1px solid var(--line)}
.src{margin:18px 0 0;color:var(--muted);font-size:13px}
@media (prefers-color-scheme:dark){.scstate.now,.sct tr.in .pn{color:#f28b82}}
</style>"""

# While play is on, fetch the page again every 30 s (only while it's on screen) and swap in the new scorecard,
# keeping each folded or open section as the reader left it.
SCORECARD_JS = """<script>(function(){
var t,busy=false;
function due(){return document.querySelector('#sc[data-live]')}
function refresh(){if(busy||!due()||document.visibilityState!=='visible')return;busy=true;
 fetch(location.href,{credentials:'same-origin',cache:'no-store'}).then(function(r){return r.ok?r.text():''}).then(function(h){
  if(!h)return;var d=new DOMParser().parseFromString(h,'text/html'),n=d.getElementById('sc'),o=document.getElementById('sc');
  if(!n||!o)return;var open={};o.querySelectorAll('details[data-k]').forEach(function(x){open[x.dataset.k]=x.open});
  n.querySelectorAll('details[data-k]').forEach(function(x){if(x.dataset.k in open)x.open=open[x.dataset.k]});
  o.replaceWith(n)}).catch(function(){}).then(function(){busy=false;schedule()})}
function schedule(){clearTimeout(t);if(due())t=setTimeout(refresh,30000)}
document.addEventListener('visibilitychange',function(){if(document.visibilityState==='visible')refresh()});
addEventListener('pageshow',function(e){if(e.persisted)refresh()});
schedule()})()</script>"""
