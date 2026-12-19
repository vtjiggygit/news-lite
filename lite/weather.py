"""The weather panel at the top of the home page and the section pages (the "Weather on top" feature flag, per
device: /weather?on=1|0, cookie lite_weather_top; default "weather_top_default" in settings.local.json).

It's drawn from the Seattle forecast lite/extras.py already keeps (Open-Meteo, refreshed in the background), so
it makes no requests of its own:

- now: icon, temperature, conditions, feels-like, today's high and low;
- sun: sunrise and sunset on an arc that shows where the sun is, and the length of the day;
- wind: speed and gusts, with a compass arrow pointing the way it blows;
- hourly: the next 24 hours (temperature, sky, chance and inches of rain), with sunrise and sunset in their places;
- daily: ten days, each with its chance and inches of rain (snow is its own line), and its high and low on a bar scaled to the ten days' range.

By default (2026-12-11) it is a one-line bar: the "now" summary with the next 24 hours as small pills beside it
(under it on a phone). The ⌄ button opens the full panel above (the user's choice after trying a compact
version); on a phone its Hourly and 10-day are tabs, on a wide screen both show. Open or not is remembered on
the device (localStorage wxOpen).
"""

import html
import math
from datetime import datetime, timedelta, timezone

FORECAST_URL = "https://forecast.weather.gov/MapClick.php?lat=47.61&lon=-122.33"
HOURS = 24
COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]

esc = html.escape


def local_now(w):
    """Seattle's wall-clock time now (naive), from the forecast's UTC offset."""
    return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=w.get("offset") or 0)


def parse(stamp):
    try:
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M")
    except (TypeError, ValueError):
        return None


def clock(when, minutes=True):
    """7:48 AM, or 7 AM with minutes=False."""
    text = when.strftime("%I:%M %p" if minutes else "%I %p")
    return text.lstrip("0")


def compass(degrees):
    return COMPASS[round((degrees or 0) / 22.5) % 16] if degrees is not None else ""


def sky(w):
    code = w.get("code") or 0
    if not w.get("is_day", True):
        return "night"
    if code in (95, 96, 99):
        return "storm"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code >= 51:
        return "rain"
    if code in (2, 3, 45, 48):
        return "cloud"
    return "clear"


def deg(value):
    return f"{round(value)}°" if value is not None else "–"


def rain_amount(item):
    """"0.11 in": the rain forecast for a day or an hour, or "" for none."""
    inches = (item or {}).get("rain_in") or 0
    return f"{inches:.2f} in" if inches >= .005 else ""


def snow_amount(item):
    inches = (item or {}).get("snow_in") or 0
    return f"{inches:.1f} in" if inches >= .05 else ""


def rain_words(day):
    """"83% rain, 0.11 in": the day's chance of rain and how much of it, whichever there are."""
    chance, amount = (day or {}).get("rain") or 0, rain_amount(day)
    if chance >= 20:
        return f"{chance}% rain" + (f", {amount}" if amount else "")
    return f"{amount} rain" if amount else ""


def amount_lines(item, snowy):
    """The cell's rain amount, and (when the strip has any snow) a line for its snow."""
    snow = snow_amount(item)
    return (f'<i class="amt">{rain_amount(item)}</i>'
            + (f'<i class="amt snow">{f"❄ {snow}" if snow else ""}</i>' if snowy else ""))


def sun_tile(today, tomorrow, now):
    rise, set_ = parse((today or {}).get("sunrise")), parse((today or {}).get("sunset"))
    if not rise or not set_:
        return ""
    length = set_ - rise
    hours, mins = divmod(int(length.total_seconds() // 60), 60)
    up = rise <= now <= set_
    frac = min(1.0, max(0.0, (now - rise) / length)) if length.total_seconds() > 0 else 0
    # The arc: a half ellipse from sunrise (left) to sunset (right); the sun sits on it by the time of day.
    angle = math.pi * (1 - frac)
    cx, cy = 60 + 50 * math.cos(angle), 46 - 36 * math.sin(angle)
    sun = (f'<circle class="wx-sundot" cx="{cx:.1f}" cy="{cy:.1f}" r="5.5"/>' if up else
           f'<circle class="wx-sundot down" cx="{10 if now < rise else 110}" cy="46" r="4.5"/>')
    if up:
        big, small = f"Sunset {clock(set_)}", f"Sunrise {clock(rise)}"
    elif now < rise:
        big, small = f"Sunrise {clock(rise)}", f"Sunset {clock(set_)}"
    else:  # after sunset: tomorrow's sunrise comes next
        nxt = parse((tomorrow or {}).get("sunrise")) or rise
        big, small = f"Sunrise {clock(nxt)}", f"Sunset {clock(set_)}"
    return ('<div class="wx-tile wx-sun"><svg viewBox="0 0 120 52" aria-hidden="true">'
            '<line class="wx-horizon" x1="4" y1="46" x2="116" y2="46"/>'
            '<path class="wx-arc" d="M10 46 A50 36 0 0 1 110 46"/>'
            f'{sun}</svg><b>{big}</b><small>{small}</small><small>{hours}h {mins:02d}m of daylight</small></div>')


def wind_tile(w, today):
    speed = w.get("wind")
    if speed is None:
        return ""
    direction = w.get("wind_dir")
    arrow = ""
    if direction is not None:
        # Wind is named for where it comes from; the arrow points where it's going.
        arrow = (f'<g transform="rotate({(direction + 180) % 360:.0f} 26 26)">'
                 '<path class="wx-arrow" d="M26 9 L32 30 L26 26 L20 30 Z"/></g>')
    gusts = f" · gusts {w['gusts']}" if w.get("gusts") else ""
    peak = (f"Up to {round(today['wind'])} mph today" if (today or {}).get("wind") is not None else "")
    words = f"From the {compass(direction)}" if direction is not None and speed else "Calm"
    return ('<div class="wx-tile wx-wind"><svg viewBox="0 0 52 52" aria-hidden="true">'
            '<circle class="wx-ring" cx="26" cy="26" r="22"/>'
            '<text x="26" y="10.5" text-anchor="middle">N</text>'
            f'{arrow}</svg><b>{speed} mph</b><small>{words}{gusts}</small><small>{peak}</small></div>')


def hours_html(w, now):
    start = now.replace(minute=0, second=0, microsecond=0)
    hours = [h for h in w.get("hourly") or [] if (parse(h["time"]) or start) >= start][:HOURS]
    if not hours:
        return ""
    end = parse(hours[-1]["time"]) + timedelta(hours=1)
    events = []
    for d in w.get("days") or []:
        for key, icon, label in (("sunrise", "🌅", "Sunrise"), ("sunset", "🌇", "Sunset")):
            when = parse(d.get(key))
            if when and now <= when < end:
                events.append((when, icon, label))
    cells, snowy = [], any(snow_amount(h) for h in hours)
    for i, h in enumerate(hours):
        when = parse(h["time"])
        rain = h.get("rain") or 0
        drop = f'<i>{rain}%</i>' if rain >= 20 else "<i></i>"
        cells.append(f'<li><small>{"Now" if i == 0 else clock(when, False)}</small><span class="ic">{h["icon"]}</span>'
                     f'<b>{deg(h.get("temp"))}</b>{drop}{amount_lines(h, snowy)}</li>')
        for ev in [e for e in events if when <= e[0] < when + timedelta(hours=1)]:
            cells.append(f'<li class="wx-ev"><small>{clock(ev[0])}</small><span class="ic">{ev[1]}</span>'
                         f'<b>{ev[2]}</b><i></i></li>')
    return f'<ol class="wx-hours" aria-label="Next 24 hours">{"".join(cells)}</ol>'


def mini_html(w, now):
    """The bar's own hourly strip: one short line per hour ("8 PM ☁️ 40°"), the next 24 hours."""
    start = now.replace(minute=0, second=0, microsecond=0)
    hours = [h for h in w.get("hourly") or [] if (parse(h["time"]) or start) >= start][:HOURS]
    cells = []
    for i, h in enumerate(hours):
        rain = h.get("rain") or 0
        cells.append(f'<li{" class=now" if i == 0 else ""}><small>{"Now" if i == 0 else clock(parse(h["time"]), False)}</small>'
                     f'<span class="ic">{h["icon"]}</span><b>{deg(h.get("temp"))}</b>'
                     f'{f"<i>{rain}%</i>" if rain >= 20 else ""}</li>')
    return f'<ol class="wx-mini" aria-label="Next 24 hours">{"".join(cells)}</ol>' if cells else ""


def days_html(w, now):
    today = now.strftime("%Y-%m-%d")
    days = [d for d in w.get("days") or [] if d.get("date", "") >= today]
    known = [v for d in days for v in (d.get("high"), d.get("low")) if v is not None]
    if not days or not known:
        return ""
    lo_all, hi_all = min(known), max(known)
    span = max(1.0, hi_all - lo_all)
    cells, snowy = [], any(snow_amount(d) for d in days)
    for i, d in enumerate(days):
        try:
            name = "Today" if i == 0 and d["date"] == today else datetime.strptime(d["date"], "%Y-%m-%d").strftime("%a")
        except (KeyError, ValueError):
            continue
        hi, lo = d.get("high"), d.get("low")
        bar = ""
        if hi is not None and lo is not None:
            top, bottom = (hi_all - hi) / span * 100, (lo - lo_all) / span * 100
            bar = f'<span class="wx-bar"><span style="top:{top:.0f}%;bottom:{bottom:.0f}%"></span></span>'
        rain = d.get("rain") or 0
        wind = f'<em>{round(d["wind"])} mph</em>' if d.get("wind") is not None else ""
        cells.append(f'<li><small>{name}</small><span class="ic">{d.get("icon", "")}</span>'
                     f'<i>{f"{rain}%" if rain >= 20 else ""}</i>{amount_lines(d, snowy)}<b>{deg(hi)}</b>{bar}<span class="lo">{deg(lo)}</span>'
                     f'{wind}</li>')
    return f'<ol class="wx-days" aria-label="10-day forecast">{"".join(cells)}</ol>'


def top_html(extras):
    """The panel, or "" when there's no forecast yet."""
    w = (extras or {}).get("weather")
    if not w or not w.get("hourly"):
        return ""
    now = local_now(w)
    days = w.get("days") or []
    at = next((i for i, d in enumerate(days) if d.get("date") == now.strftime("%Y-%m-%d")), None)
    today = days[at] if at is not None else None
    tomorrow = days[at + 1] if at is not None and at + 1 < len(days) else None
    hi = deg(today["high"]) if today and today.get("high") is not None else deg(w.get("high"))
    lo = deg(today["low"]) if today and today.get("low") is not None else deg(w.get("low"))
    feels = (f"<span>Feels like {w['feels']}°</span>" if w.get("feels") is not None and w["feels"] != w["temp"]
             else "")
    rain = f" · {rain_words(today)}" if rain_words(today) else ""
    snow = f"{snow_amount(today)} snow" if snow_amount(today) else ""
    fold_bits = [f"{w['icon']} {w['temp']}°", f"H {hi} L {lo}"]
    if w.get("wind") is not None:
        fold_bits.append(f"💨 {w['wind']} mph")
    rise, set_ = parse((today or {}).get("sunrise")), parse((today or {}).get("sunset"))
    if rise and set_:
        nxt = parse((tomorrow or {}).get("sunrise")) or rise
        fold_bits.append(f"🌇 {clock(set_)}" if rise <= now <= set_ else f"🌅 {clock(rise if now < rise else nxt)}")
    line = [f"Feels {w['feels']}°"] if w.get("feels") is not None and w["feels"] != w["temp"] else []
    line.append(f"H {hi} L {lo}")
    line += [words for words in (rain_words(today), snow) if words]
    bar = (f'<div class="wxb"><a class="wxb-now" href="{FORECAST_URL}" rel="noopener noreferrer" '
           'title="Forecast from the National Weather Service">'
           f'<span class="ic">{w["icon"]}</span><span class="wxb-temp">{w["temp"]}°</span>'
           f'<span class="wxb-desc"><b>{esc(w["words"])} <span>· Seattle</span></b><small>{" · ".join(f"<span>{bit}</span>" for bit in line)}</small></span></a>'
           f'{mini_html(w, now)}'
           '<button type="button" class="wxb-open" aria-label="Show the full forecast" aria-expanded="false">'
           '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button></div>')
    return (f'<section class="wx {sky(w)} folded" id="wx" aria-label="Seattle weather">{bar}'
            '<div class="wx-head"><span class="wx-place"><span aria-hidden="true">📍</span>Seattle</span>'
            f'<span class="wx-fold-line">{esc(" · ".join(fold_bits))}</span>'
            f'<a class="wx-src" href="{FORECAST_URL}" rel="noopener noreferrer">NWS forecast ›</a>'
            '<button type="button" class="wx-fold" aria-label="Back to the one-line view" aria-expanded="true">'
            '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 15l6-6 6 6"/></svg></button></div>'
            '<div class="wx-body"><div class="wx-left">'
            f'<div class="wx-now"><span class="ic">{w["icon"]}</span><span class="wx-temp">{w["temp"]}°</span>'
            f'<span class="wx-desc"><b>{esc(w["words"])}</b><small>{feels}<span>H {hi} · L {lo}{rain}</span>{f"<span>{snow}</span>" if snow else ""}</small></span></div>'
            f'<div class="wx-tiles">{sun_tile(today, tomorrow, now)}{wind_tile(w, today)}</div></div>'
            '<div class="wx-right"><div class="wx-tabs" role="tablist">'
            '<button type="button" role="tab" aria-selected="true" data-wx="hours">Hourly</button>'
            '<button type="button" role="tab" aria-selected="false" data-wx="days">10-day</button></div>'
            f'<h3 class="wx-lbl">Next 24 hours</h3>{hours_html(w, now)}'
            f'<h3 class="wx-lbl">10 days</h3>{days_html(w, now)}</div></div></section>'
            + WEATHER_JS)


WEATHER_CSS = """<style>
.wx{--wxg1:#eaf4ff;--wxg2:#d6e8fb;--ink:#1c2733;--chip:rgba(255,255,255,.72);--edge:rgba(28,39,51,.09);--rain:#1a6fd6;
 position:relative;margin:12px 0 2px;padding:12px 16px 10px;border-radius:18px;color:var(--ink);
 background:linear-gradient(155deg,var(--wxg1),var(--wxg2));box-shadow:0 1px 2px rgba(20,40,80,.06),0 2px 10px rgba(20,40,80,.07);
 border:1px solid var(--edge);overflow:hidden}
.wx::after{content:"";position:absolute;inset:0;pointer-events:none;
 background:radial-gradient(120% 90% at 100% 0,rgba(255,255,255,.55),rgba(255,255,255,0) 60%)}
.wx.cloud{--wxg1:#f1f4f8;--wxg2:#dfe5ee}
.wx.rain{--wxg1:#e9eef5;--wxg2:#d3dce8}
.wx.snow{--wxg1:#f4f8fc;--wxg2:#e2ebf5}
.wx.storm{--wxg1:#eeecf6;--wxg2:#dcd8ec}
.wx.night{--wxg1:#eef0fa;--wxg2:#dde1f3}
.wx>*{position:relative;z-index:1}
.wx small{font-size:12.5px;opacity:.82}
.wx .ic{line-height:1;font-family:"Segoe UI Emoji","Apple Color Emoji","Noto Color Emoji",sans-serif}
.wx-head{display:flex;align-items:center;gap:10px;min-height:28px}
.wx-place{display:flex;align-items:center;gap:6px;font-size:15px;font-weight:700;letter-spacing:.2px}
.wx-place span{font-size:13px}
.wx-fold-line{display:none;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:14px;opacity:.9}
.wx-src{margin-left:auto;color:#1a5fb4;font-size:12.5px;font-weight:600;white-space:nowrap}
.wx-src:hover{text-decoration:underline}
.wx-fold{flex:none;display:grid;place-items:center;width:30px;height:30px;padding:0;border:0;border-radius:50%;
 background:var(--chip);color:var(--ink);box-shadow:inset 0 0 0 1px var(--edge);cursor:pointer}
.wx-fold svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round;
 transition:transform .2s}
.wx-body{display:flex;flex-direction:column;gap:10px;margin-top:4px}
.wx-now{display:flex;align-items:center;gap:12px}
.wx-now .ic{font-size:44px}
.wx-temp{font-size:54px;font-weight:200;line-height:1;letter-spacing:-2px;font-variant-numeric:tabular-nums}
.wx-desc{display:flex;flex-direction:column;gap:3px;min-width:0}
.wx-desc b{font-size:18px;font-weight:600}
.wx-desc small{display:flex;flex-wrap:wrap;column-gap:8px;font-size:13px}
.wx-desc small span{white-space:nowrap}
.wx-tiles{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:10px}
.wx-tile{display:flex;flex-direction:column;gap:2px;min-width:0;padding:8px 12px 9px;border-radius:14px;
 background:var(--chip);box-shadow:inset 0 0 0 1px var(--edge)}
.wx-tile b{font-size:15px;font-weight:600;white-space:nowrap}
.wx-tile small{font-size:12px;line-height:1.35;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wx-sun{display:grid;grid-template-columns:52px 1fr;column-gap:10px;align-items:center}
.wx-sun svg{grid-row:span 3;width:52px;height:26px}
.wx-arc{fill:none;stroke:rgba(28,39,51,.35);stroke-width:1.6;stroke-dasharray:3 4}
.wx-horizon{stroke:rgba(28,39,51,.22);stroke-width:1}
.wx-sundot{fill:#f5b300;filter:drop-shadow(0 0 4px rgba(245,179,0,.7))}
.wx-sundot.down{fill:rgba(245,179,0,.5);filter:none}
.wx-wind{display:grid;grid-template-columns:42px 1fr;column-gap:10px;align-items:center}
.wx-wind svg{grid-row:span 3;width:42px;height:42px}
.wx-ring{fill:rgba(255,255,255,.6);stroke:rgba(28,39,51,.25);stroke-width:1.4}
.wx-wind text{fill:rgba(28,39,51,.7);font:700 7.5px -apple-system,"Segoe UI",sans-serif}
.wx-arrow{fill:#1a6fd6}
.wx-tabs{display:flex;gap:4px;width:max-content;padding:3px;border-radius:999px;background:rgba(28,39,51,.07)}
.wx-tabs button{padding:5px 14px;border:0;border-radius:999px;background:none;color:rgba(28,39,51,.7);font:inherit;
 font-size:13px;font-weight:600;cursor:pointer}
.wx-tabs button[aria-selected=true]{background:#fff;color:var(--ink);box-shadow:0 1px 2px rgba(0,0,0,.1)}
.wx-lbl{display:none;margin:0 0 4px;font-size:11.5px;font-weight:700;letter-spacing:.7px;text-transform:uppercase;opacity:.75}
.wx-hours,.wx-days{display:flex;gap:2px;margin:8px -18px 0;padding:0 14px 4px;list-style:none;overflow-x:auto;
 scrollbar-width:none;overscroll-behavior-x:contain;scroll-snap-type:x proximity}
.wx-hours::-webkit-scrollbar,.wx-days::-webkit-scrollbar{display:none}
.wx-hours li,.wx-days li{flex:none;display:flex;flex-direction:column;align-items:center;gap:4px;min-width:52px;
 padding:6px 3px 4px;border-radius:12px;scroll-snap-align:start;font-variant-numeric:tabular-nums}
.wx-hours li:first-child{background:var(--chip);box-shadow:inset 0 0 0 1px var(--edge)}
.wx-hours .ic{font-size:22px}
.wx-hours b,.wx-days b{font-size:16px;font-weight:600}
.wx-hours i,.wx-days i{min-height:13px;line-height:13px;color:var(--rain);font-size:11.5px;font-style:normal;font-weight:700}
.wx-hours i.amt,.wx-days i.amt{margin-top:-2px;font-size:11px;font-weight:600;white-space:nowrap}
.wx-hours i.snow,.wx-days i.snow{color:#5b6b8c}
.wx-hours .wx-ev{min-width:66px}
.wx-hours .wx-ev b{font-size:13px;font-weight:600}
.wx-days li{min-width:62px}
.wx-days .ic{font-size:22px}
.wx-days li:first-child small{font-weight:700;opacity:1}
.wx-bar{position:relative;width:6px;height:34px;border-radius:3px;background:rgba(28,39,51,.1)}
.wx-bar span{position:absolute;left:0;right:0;min-height:6px;border-radius:3px;background:linear-gradient(#f2a93b,#5aa3e8)}
.wx-days .lo{font-size:14px;opacity:.75}
.wx-days em{font-size:11px;font-style:normal;opacity:.7;white-space:nowrap}
.wx-right{min-width:0}
.wx [data-pane]:not([data-pane=on]){display:none}
/* folded (the default): the one-line bar */
.wxb{display:none}
.wx.folded{padding:8px 12px 7px 14px;border-radius:16px}
.wx.folded::after{display:none}
.wx.folded .wx-head,.wx.folded .wx-body{display:none}
.wx.folded .wxb{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-areas:"now open" "mini mini";
 align-items:center;gap:4px 10px}
.wxb-now{grid-area:now;display:flex;align-items:center;gap:8px;min-width:0;color:var(--ink)}
.wxb-now .ic{font-size:28px}
.wxb-temp{font-size:32px;font-weight:300;line-height:1;letter-spacing:-1px;font-variant-numeric:tabular-nums}
.wxb-desc{display:flex;flex-direction:column;min-width:0;line-height:1.25}
.wxb-desc b{font-size:15px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wxb-desc b span{font-weight:400;opacity:.75}
.wxb-desc small{font-size:12.5px;opacity:.85;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@media (max-width:640px){.wxb-desc b span{display:none}.wxb-desc small{white-space:normal}.wxb-desc small span{white-space:nowrap}}
.wxb-open{grid-area:open;display:grid;place-items:center;width:28px;height:28px;padding:0;border:0;border-radius:50%;
 background:var(--chip);color:var(--ink);box-shadow:inset 0 0 0 1px var(--edge);cursor:pointer}
.wxb-open svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}
.wx-mini{grid-area:mini;display:flex;gap:4px;min-width:0;margin:0 -12px 0 -14px;padding:0 12px 1px;list-style:none;
 overflow-x:auto;scrollbar-width:none;overscroll-behavior-x:contain}
.wx-mini::-webkit-scrollbar{display:none}
.wx-mini li{flex:none;display:flex;align-items:center;gap:4px;padding:3px 9px;border-radius:999px;
 background:var(--chip);box-shadow:inset 0 0 0 1px var(--edge);font-variant-numeric:tabular-nums;white-space:nowrap;line-height:1.2}
.wx-mini li.now{background:#fff;box-shadow:inset 0 0 0 1px rgba(26,111,214,.35)}
.wx-mini small{font-size:11.5px;opacity:.8}
.wx-mini .ic{font-size:15px}
.wx-mini b{font-size:13.5px;font-weight:600}
.wx-mini i{color:var(--rain);font-size:10.5px;font-style:normal;font-weight:700}
@media (min-width:980px){
 .wx.folded{padding:8px 14px 8px 18px}
 .wx.folded .wxb{grid-template-columns:auto minmax(0,1fr) auto;grid-template-areas:"now mini open";column-gap:22px}
 .wx-mini{margin:0;padding:0;-webkit-mask-image:linear-gradient(to right,#000 calc(100% - 40px),transparent);
  mask-image:linear-gradient(to right,#000 calc(100% - 40px),transparent)}}
@media (max-width:420px){.wx{padding:10px 14px 8px}.wx-hours,.wx-days{margin:8px -14px 0;padding:0 10px 2px}
 .wx-now .ic{font-size:40px}.wx-temp{font-size:48px}.wx-tiles{gap:8px;margin-top:8px}.wx-tile{padding:8px 10px}
 .wx-sun,.wx-wind{grid-template-columns:36px 1fr;column-gap:8px}.wx-sun svg{width:36px;height:18px}.wx-wind svg{width:36px;height:36px}
 .wx-tile b{font-size:14px}.wx-tile small{font-size:11.5px}}
@media (min-width:980px){
 .wx{padding:16px 22px 14px}
 .wx-body{display:grid;grid-template-columns:minmax(300px,340px) minmax(0,1fr);gap:24px;align-items:start}
 .wx-tiles{grid-template-columns:1fr;gap:8px}
 .wx-bar{height:28px}
 .wx-right{padding-left:24px;border-left:1px solid var(--edge)}
 .wx-tabs{display:none}
 .wx-lbl{display:block}
 .wx [data-pane]{display:flex!important}
 .wx-hours,.wx-days{margin:0 0 10px;padding:0 0 2px}
 .wx-hours li,.wx-days li{padding:6px 4px}}
</style>"""

# Tabs (phones), folding (remembered on the device), and drag-to-scroll the strips with a mouse.
WEATHER_JS = """<script>(function(){
var wx=document.getElementById('wx');if(!wx)return;
var hours=wx.querySelector('.wx-hours'),days=wx.querySelector('.wx-days');
if(hours)hours.dataset.pane='on';if(days)days.dataset.pane='';
var pick=null;try{pick=localStorage.getItem('wxTab')}catch(e){}
function show(t){wx.querySelectorAll('.wx-tabs button').forEach(function(b){b.setAttribute('aria-selected',b.dataset.wx===t)});
 if(hours)hours.dataset.pane=t==='hours'?'on':'';if(days)days.dataset.pane=t==='days'?'on':''}
if(pick==='days')show('days');
wx.querySelectorAll('.wx-tabs button').forEach(function(b){b.addEventListener('click',function(){show(b.dataset.wx);
 try{localStorage.setItem('wxTab',b.dataset.wx)}catch(e){}})});
var fold=wx.querySelector('.wx-fold');
function setFold(on){wx.classList.toggle('folded',on);try{localStorage.setItem('wxOpen',on?'0':'1')}catch(e){}}
try{wx.classList.toggle('folded',localStorage.getItem('wxOpen')!=='1')}catch(e){}
fold.addEventListener('click',function(){setFold(true)});
wx.querySelector('.wxb-open').addEventListener('click',function(){setFold(false)});
[hours,days,wx.querySelector('.wx-mini')].forEach(function(s){if(!s)return;var down=false,x0=0,s0=0;
 s.addEventListener('pointerdown',function(e){if(e.pointerType!=='mouse')return;down=true;x0=e.clientX;s0=s.scrollLeft});
 addEventListener('pointermove',function(e){if(down)s.scrollLeft=s0-(e.clientX-x0)});
 addEventListener('pointerup',function(){down=false})});
})()</script>"""
