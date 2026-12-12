"""The weather panel at the top of the home page and the section pages (the "Weather on top" feature flag, per
device: /weather?on=1|0, cookie lite_weather_top; default "weather_top_default" in settings.local.json).

It's drawn from the Seattle forecast lite/extras.py already keeps (Open-Meteo, refreshed in the background), so
it makes no requests of its own:

- now: icon, temperature, conditions, feels-like, today's high/low and chance of rain;
- one line of sunrise, sunset (and the day's length) and wind (speed, direction arrow, gusts, today's peak);
- hourly: the next 24 hours (sky, temperature, chance of rain), with sunrise and sunset in their places;
- daily: ten days (sky, chance of rain, high and low, peak wind).

Compact by design (2026-12-11: the first, roomier version took too much space): on a phone, Hourly and 10-day
are tabs in one short strip; on a wide screen both strips show, one line each. The panel also folds to just the
"now" line (remembered on the device).
"""

import html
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


def arrow_svg(direction):
    """A small arrow pointing the way the wind blows (wind is named for where it comes from)."""
    if direction is None:
        return ""
    return (f'<svg class="wx-arw" viewBox="0 0 12 12" aria-hidden="true" style="transform:rotate({(direction + 180) % 360:.0f}deg)">'
            '<path d="M6 1 L10 10 L6 8 L2 10 Z"/></svg>')


def meta_html(w, today, tomorrow, now):
    bits = []
    rise, set_ = parse((today or {}).get("sunrise")), parse((today or {}).get("sunset"))
    if rise and set_:
        length = set_ - rise
        h, m = divmod(int(length.total_seconds() // 60), 60)
        if now > set_:  # after sunset: tomorrow's sunrise comes next
            rise = parse((tomorrow or {}).get("sunrise")) or rise
            bits.append(f'<span>🌇 {clock(set_)}</span><span>🌅 {clock(rise)}</span>')
        else:
            bits.append(f'<span>🌅 {clock(rise)}</span><span>🌇 {clock(set_)} <em>{h}h {m:02d}m</em></span>')
    if w.get("wind") is not None:
        extra = []
        if w.get("gusts"):
            extra.append(f"gusts {w['gusts']}")
        if (today or {}).get("wind") is not None:
            extra.append(f"max {round(today['wind'])}")
        where = f" {compass(w.get('wind_dir'))}" if w.get("wind") else ""
        bits.append(f'<span>{arrow_svg(w.get("wind_dir"))}{w["wind"]} mph{where}'
                    f'{f" <em>{" · ".join(extra)}</em>" if extra else ""}</span>')
    return f'<div class="wx-meta">{"".join(bits)}</div>'


def hours_html(w, now):
    start = now.replace(minute=0, second=0, microsecond=0)
    hours = [h for h in w.get("hourly") or [] if (parse(h["time"]) or start) >= start][:HOURS]
    if not hours:
        return ""
    end = parse(hours[-1]["time"]) + timedelta(hours=1)
    events = []
    for d in w.get("days") or []:
        for key, icon, label in (("sunrise", "🌅", "Rise"), ("sunset", "🌇", "Set")):
            when = parse(d.get(key))
            if when and now <= when < end:
                events.append((when, icon, label))
    cells = ['<li class="wx-lbl" aria-hidden="true">24h</li>']
    for i, h in enumerate(hours):
        when = parse(h["time"])
        rain = h.get("rain") or 0
        cells.append(f'<li{" class=now" if i == 0 else ""}><small>{"Now" if i == 0 else clock(when, False)}</small>'
                     f'<span class="ic">{h["icon"]}</span><b>{deg(h.get("temp"))}</b><i>{f"{rain}%" if rain >= 20 else ""}</i></li>')
        for ev in [e for e in events if when <= e[0] < when + timedelta(hours=1)]:
            cells.append(f'<li class="wx-ev"><small>{clock(ev[0]).replace(" AM", "").replace(" PM", "")}</small>'
                         f'<span class="ic">{ev[1]}</span><b>{ev[2]}</b><i></i></li>')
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
    if not days:
        return ""
    cells = ['<li class="wx-lbl" aria-hidden="true">10d</li>']
    for i, d in enumerate(days):
        try:
            name = "Today" if i == 0 and d["date"] == today else datetime.strptime(d["date"], "%Y-%m-%d").strftime("%a")
        except (KeyError, ValueError):
            continue
        rain = d.get("rain") or 0
        wind = f'{round(d["wind"])} mph' if d.get("wind") is not None else ""
        cells.append(f'<li><small>{name}</small><span class="ic">{d.get("icon", "")}</span>'
                     f'<b>{deg(d.get("high"))}<span class="lo">{deg(d.get("low"))}</span></b>'
                     f'<i>{f"{rain}%" if rain >= 20 else ""}</i><em>{wind}</em></li>')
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
    line = []
    if w.get("feels") is not None and w["feels"] != w["temp"]:
        line.append(f"Feels {w['feels']}°")
    line.append(f"H {hi} L {lo}")
    rain = (today or {}).get("rain") or 0
    if rain >= 20:
        line.append(f"{rain}% rain")
    return (f'<section class="wx {sky(w)} folded" id="wx" aria-label="Seattle weather">'
            f'<a class="wx-now" href="{FORECAST_URL}" rel="noopener noreferrer" title="Forecast from the National Weather Service">'
            f'<span class="ic">{w["icon"]}</span><span class="wx-temp">{w["temp"]}°</span>'
            f'<span class="wx-desc"><b>{esc(w["words"])} <span>· Seattle</span></b><small>{" · ".join(line)}</small></span></a>'
            f'{mini_html(w, now)}'
            '<button type="button" class="wx-fold" aria-label="Show the full forecast" aria-expanded="false">'
            '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 15l6-6 6 6"/></svg></button>'
            f'{meta_html(w, today, tomorrow, now)}'
            '<div class="wx-tabs" role="tablist">'
            '<button type="button" role="tab" aria-selected="true" data-wx="hours">Hourly</button>'
            '<button type="button" role="tab" aria-selected="false" data-wx="days">10-day</button></div>'
            f'<div class="wx-strips">{hours_html(w, now)}{days_html(w, now)}</div></section>'
            + WEATHER_JS)


WEATHER_CSS = """<style>
.wx{--wxg1:#4f97dd;--wxg2:#2a64ad;position:relative;display:grid;grid-template-columns:minmax(0,1fr) auto;
 grid-template-areas:"now now" "meta tabs" "strips strips";align-items:center;gap:6px 10px;margin:10px 0 2px;
 padding:8px 12px 6px 14px;border-radius:16px;color:#fff;background:linear-gradient(155deg,var(--wxg1),var(--wxg2));
 box-shadow:0 1px 8px rgba(20,40,80,.16);overflow:hidden}
.wx.cloud{--wxg1:#7a8ba1;--wxg2:#45536a}
.wx.rain{--wxg1:#566a84;--wxg2:#283446}
.wx.snow{--wxg1:#93a9c2;--wxg2:#5a7190}
.wx.storm{--wxg1:#4b4770;--wxg2:#1f1c35}
.wx.night{--wxg1:#1f2b4d;--wxg2:#0b1226}
.wx .ic{line-height:1;font-family:"Segoe UI Emoji","Apple Color Emoji","Noto Color Emoji",sans-serif}
.wx-now{grid-area:now;display:flex;align-items:center;gap:8px;min-width:0;padding-right:34px;color:#fff}
.wx-now .ic{font-size:28px}
.wx-temp{font-size:32px;font-weight:300;line-height:1;letter-spacing:-1px;font-variant-numeric:tabular-nums}
.wx-desc{display:flex;flex-direction:column;min-width:0;line-height:1.25}
.wx-desc b{font-size:15px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wx-desc b span{font-weight:400;opacity:.75}
.wx-desc small{font-size:12.5px;opacity:.85;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wx-fold{position:absolute;top:8px;right:10px;z-index:1;display:grid;place-items:center;width:28px;height:28px;padding:0;border:0;border-radius:50%;
 background:rgba(255,255,255,.14);color:#fff;cursor:pointer}
.wx-fold svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round;
 transition:transform .2s}
.wx-meta{grid-area:meta;display:flex;flex-wrap:wrap;gap:2px 12px;min-width:0;font-size:12.5px;line-height:1.35}
.wx-meta span{display:inline-flex;align-items:center;gap:4px;white-space:nowrap}
.wx-meta em{font-style:normal;opacity:.72}
.wx-arw{width:11px;height:11px;fill:#fff}
.wx-tabs{grid-area:tabs;display:flex;gap:2px;padding:2px;border-radius:999px;background:rgba(0,0,0,.2)}
.wx-tabs button{padding:3px 10px;border:0;border-radius:999px;background:none;color:rgba(255,255,255,.85);font:inherit;
 font-size:12px;font-weight:600;cursor:pointer}
.wx-tabs button[aria-selected=true]{background:rgba(255,255,255,.95);color:#1d2a3d}
.wx-strips{grid-area:strips;min-width:0;margin:0 -12px 0 -14px}
.wx-hours,.wx-days{display:flex;margin:0;padding:0 8px;list-style:none;overflow-x:auto;scrollbar-width:none;
 overscroll-behavior-x:contain}
.wx-hours::-webkit-scrollbar,.wx-days::-webkit-scrollbar{display:none}
.wx-hours li,.wx-days li{flex:none;display:flex;flex-direction:column;align-items:center;gap:1px;min-width:44px;
 padding:3px 2px;border-radius:10px;font-variant-numeric:tabular-nums;line-height:1.2}
.wx-strips small{font-size:11px;opacity:.8;white-space:nowrap}
.wx-strips .ic{font-size:18px;margin:1px 0}
.wx-strips b{font-size:13.5px;font-weight:600;white-space:nowrap}
.wx-strips i{min-height:12px;color:#a9dcff;font-size:10.5px;font-style:normal;font-weight:700;line-height:12px}
.wx-hours li.now{background:rgba(255,255,255,.14)}
.wx-hours .wx-ev b{font-size:11.5px;font-weight:600}
.wx-days li{min-width:54px}
.wx-days li:nth-child(2) small{font-weight:700;opacity:1}
.wx-days .lo{margin-left:4px;font-weight:400;opacity:.7}
.wx-days em{font-size:10px;font-style:normal;opacity:.65;white-space:nowrap}
.wx-days i{min-height:0}
.wx-days i:empty{display:none}
.wx-lbl{display:none!important}
.wx [data-pane]:not([data-pane=on]){display:none}
/* folded (the default since 2026-12-11): the "now" line with the hourly strip beside it (under it on a phone) */
.wx-mini{display:none}
.wx.folded{grid-template-areas:"now now" "mini mini";padding-bottom:7px;row-gap:4px}
.wx.folded .wx-mini{grid-area:mini;display:flex;gap:4px;min-width:0;margin:0 -12px 0 -14px;padding:0 12px 1px;list-style:none;
 overflow-x:auto;scrollbar-width:none;overscroll-behavior-x:contain}
.wx-mini::-webkit-scrollbar{display:none}
.wx-mini li{flex:none;display:flex;align-items:center;gap:4px;padding:3px 9px;border-radius:999px;
 background:rgba(255,255,255,.1);font-variant-numeric:tabular-nums;white-space:nowrap;line-height:1.2}
.wx-mini li.now{background:rgba(255,255,255,.22)}
.wx-mini small{font-size:11.5px;opacity:.8}
.wx-mini .ic{font-size:15px}
.wx-mini b{font-size:13.5px;font-weight:600}
.wx-mini i{color:#a9dcff;font-size:10.5px;font-style:normal;font-weight:700}
@media (max-width:640px){.wx-desc b span{display:none}}
.wx.folded .wx-meta,.wx.folded .wx-tabs,.wx.folded .wx-strips{display:none}
.wx:not(.folded) .wx-mini{display:none}
.wx.folded .wx-fold svg{transform:rotate(180deg)}
@media (min-width:980px){
 .wx{grid-template-columns:auto minmax(0,1fr);grid-template-areas:"now meta" "strips strips";
  column-gap:22px;padding:8px 14px 6px 18px}
 .wx-now{padding-right:0}
 .wx-meta{justify-content:flex-end;padding-right:36px;font-size:13px}
 .wx-tabs{display:none}
 .wx-strips{display:flex;flex-direction:column;gap:2px;margin:0 -14px 0 -18px}
 .wx [data-pane]{display:flex!important}
 .wx-hours,.wx-days{padding:0 12px}
 .wx-lbl{display:flex!important;justify-content:center;min-width:34px!important;font-size:10.5px;font-weight:700;
  letter-spacing:.6px;text-transform:uppercase;opacity:.6}
 .wx-days li{flex:0 0 116px;flex-direction:row;flex-wrap:wrap;justify-content:center;column-gap:6px;padding:4px 4px}
 .wx-days li small{width:100%;text-align:center}
 .wx-days em{width:100%;text-align:center}
 .wx.folded{grid-template-areas:"now mini";padding-bottom:8px}
 .wx.folded .wx-mini{margin:0;padding:0 34px 0 0;
  -webkit-mask-image:linear-gradient(to right,#000 calc(100% - 60px),transparent calc(100% - 34px));
  mask-image:linear-gradient(to right,#000 calc(100% - 60px),transparent calc(100% - 34px))}
 .wx.folded .wx-fold{top:50%;margin-top:-14px}}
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
function setFold(on){wx.classList.toggle('folded',on);fold.setAttribute('aria-expanded',!on);
 fold.setAttribute('aria-label',on?'Show the full forecast':'Back to the one-line view')}
try{setFold(localStorage.getItem('wxOpen')!=='1')}catch(e){}
fold.addEventListener('click',function(){var on=!wx.classList.contains('folded');setFold(on);
 try{localStorage.setItem('wxOpen',on?'0':'1')}catch(e){}});
[hours,days,wx.querySelector('.wx-mini')].forEach(function(s){if(!s)return;var down=false,x0=0,s0=0;
 s.addEventListener('pointerdown',function(e){if(e.pointerType!=='mouse')return;down=true;x0=e.clientX;s0=s.scrollLeft});
 addEventListener('pointermove',function(e){if(down)s.scrollLeft=s0-(e.clientX-x0)});
 addEventListener('pointerup',function(){down=false})});
})()</script>"""
