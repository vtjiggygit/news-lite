"""Shared machinery for the ad-free readers: fetching, caching, HTML cleaning, the PIN lock and the pages.

Each site module (lite/sites/*.py) supplies a Site subclass that knows how to read that site's front page
and articles; everything a reader sees is rendered here so all the sites look and behave the same.
"""

import collections
import gzip
import hashlib
import hmac
import html
import http.cookies
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bs4 import BeautifulSoup, Comment

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")

FRONT_TTL = 180      # seconds to cache a front page
ARTICLE_TTL = 1800   # seconds to cache an article
LIVE_TTL = 120       # live blogs change by the minute
# Most requests one reader may make to its source site per minute, so a bot that finds a public URL
# can't get this IP blocked. Cached pages are still served once the budget is spent.
UPSTREAM_PER_MINUTE = int(os.environ.get("NEWS_LITE_UPSTREAM_PER_MINUTE", "60"))


# --------------------------------------------------------------------------- fetching / cache

class UpstreamBusy(Exception):
    pass


class NotAnArticle(Exception):
    """The requested page exists but isn't something the reader can show (a hub page, a video...)."""


class Fetcher:
    def __init__(self, per_minute=UPSTREAM_PER_MINUTE):
        self.per_minute = per_minute
        self.times = collections.deque()
        self.lock = threading.Lock()

    def _spend(self):
        now = time.monotonic()
        with self.lock:
            while self.times and now - self.times[0] > 60:
                self.times.popleft()
            if len(self.times) >= self.per_minute:
                raise UpstreamBusy()
            self.times.append(now)

    def get(self, url, accept="text/html,application/xhtml+xml"):
        self._spend()
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip", "Accept-Language": "en-US,en;q=0.9"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
            return r.geturl(), data.decode("utf-8", errors="replace")

    def json(self, url):
        return json.loads(self.get(url, accept="application/json")[1])


class Cache:
    def __init__(self, limit=400):
        self.items = {}
        self.limit = limit
        self.lock = threading.Lock()

    def get(self, key, ttl, loader):
        """Cached value, reloaded after `ttl` seconds. Serves the stale copy if a reload fails."""
        with self.lock:
            hit = self.items.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        try:
            value = loader()
        except Exception:
            if hit:
                return hit[1]
            raise
        with self.lock:
            self.items[key] = (time.time(), value)
            if len(self.items) > self.limit:
                for old in sorted(self.items, key=lambda k: self.items[k][0])[: self.limit // 4]:
                    del self.items[old]
        return value


# --------------------------------------------------------------------------- small helpers

def plain_text(value):
    """Text from a field that may carry markup (<br />, highlight tags) and entities."""
    value = re.sub(r"(?i)<br\s*/?>", " ", str(value or ""))
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", value)).split())


def parse_time(value):
    """datetime from an ISO string or epoch milliseconds; None if it can't be read."""
    if value in (None, "", "None"):
        return None
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            return datetime.fromtimestamp(int(value) / 1000, timezone.utc)
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def format_time(dt, fmt="%b %d, %Y · %I:%M %p"):
    """A timestamp in this machine's local time zone."""
    return dt.astimezone().strftime(fmt).replace(" 0", " ") if dt else ""


def next_data(page):
    """The __NEXT_DATA__ JSON a Next.js page embeds, or {}."""
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', page, re.S)
    return json.loads(m.group(1)) if m else {}


def ld_json(soup, types):
    """First schema.org object of one of `types` from a page's ld+json blocks (including @graph)."""
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            obj = stack.pop(0)
            if isinstance(obj, dict):
                kind = obj.get("@type")  # a string, or a list like ["WebPage", "FAQPage"]
                if any(isinstance(k, str) and k in types for k in (kind if isinstance(kind, list) else [kind])):
                    return obj
                stack.extend(obj.get("@graph") or [])
    return {}


def srcset_pick(srcset, target=800):
    """The srcset candidate whose width is closest to `target`.

    Candidates are matched as "URL <n>w" pairs rather than split on commas, because image URLs can
    themselves contain commas (WordPress: ?resize=300,169).
    """
    candidates = re.findall(r"(\S+)\s+(\d+)w", srcset or "")
    if not candidates:
        first = (srcset or "").strip().split()
        return first[0] if first else None
    return min(candidates, key=lambda c: abs(int(c[1]) - target))[0].lstrip(",")


def safe_url(url):
    """Percent-encode spaces and non-ASCII characters (e.g. a "©" in an image file name)."""
    return re.sub(r"[^\x21-\x7e]", lambda m: urllib.parse.quote(m.group(0)), url or "")


def story(title, link, image="", summary="", published=None, live=False, kicker=""):
    return {"title": plain_text(title), "link": link, "image": safe_url(image), "summary": plain_text(summary),
            "published": published, "live": live, "kicker": plain_text(kicker)}


# --------------------------------------------------------------------------- HTML cleaning

KEEP_TAGS = {"p", "h2", "h3", "ul", "ol", "li", "blockquote", "figure", "figcaption", "img", "a", "strong", "em",
             "u", "sub", "sup", "code", "pre", "table", "thead", "tbody", "tr", "th", "td", "br", "hr"}
RENAME_TAGS = {"b": "strong", "i": "em", "cite": "em", "h1": "h2", "h4": "h3", "h5": "h3", "h6": "h3"}
DROP_TAGS = ["script", "style", "noscript", "iframe", "form", "button", "svg", "video", "audio", "nav", "footer",
             "object", "embed", "template", "canvas", "input", "select", "textarea", "dialog", "source", "link",
             "meta", "aside"]
# class/id fragments of ad slots, promos, share bars and the like (matched between -, _ or the ends)
JUNK_CLASS = re.compile(r"(?:^|[-_])(?:ad|ads|adslot|advert|advertisement|sponsor|sponsored|promo|newsletter|"
                        r"subscribe|signup|share|sharing|social|related|recirc|outbrain|taboola|affiliate|"
                        r"commerce|paywall|comments?|disclosure|toc)(?:[-_]|$)", re.I)
JUNK_TEXT = re.compile(r"^(?:advertisement|sponsored|sign up for|subscribe to|read more:|see also:|related:|"
                       r"also read|watch this:|follow us|click here to|get the .{0,40}newsletter|learn more:|"
                       r"link: learn more|do you have an opinion on the issues raised|"
                       r"the following links will direct you to the rates and fees)", re.I)
# Affiliate asides left in running text once their links are gone: "( learn more )", "(see rates and fees)"
ASIDE = (r"(?:learn more|terms apply|(?:see )?rates (?:and|&) fees"
         r"(?: for (?:the )?[^;,()–—]{1,60})?)")  # "see rates and fees for the Bilt Blue"
INLINE_JUNK = re.compile(
    rf"\s*\(\s*{ASIDE}(?:\s*;\s*{ASIDE})*\s*\)"        # "(see rates and fees)", "(… for X; see rates and fees for Y)"
    rf"|\s*[;,]\s*{ASIDE}\s*(?=\))"                      # "(every four years, see rates and fees)"
    rf"|\s*[–—]\s*{ASIDE}\s*[–—]",   # "Card — see rates and fees — will earn"
    re.I)
ASIDE_LINK = re.compile(rf"\s*{ASIDE}\s*", re.I)
# affiliate / tracking redirects: keep the words, drop the link
AFFILIATE_LINK = re.compile(r"linksynergy|redirectingat|skimlinks|skimresources|anrdoezrs|dpbolvw|jdoqocy|tkqlhce|"
                            r"kqzyfj|amzn\.to|[?&]tag=|awin1|pntra|sjv\.io|shareasale|go\.skim|avantlink|"
                            r"[?&]utm_|/oc/\d|onemileatatime\.com/go/", re.I)
EMPTY_CHECK = ("p", "li", "h2", "h3", "figure", "figcaption", "blockquote", "strong", "em", "a", "ul", "ol", "table")


def clean_html(fragment, base, local_link, drop=(), junk_text=None, strip_text=None):
    """Rebuild an article-body fragment with a small tag whitelist, no ads, and links pointing at this reader.

    `local_link(url)` returns our /read/ path for a URL we can show, else None. `drop` lists extra CSS
    selectors to delete, `junk_text` an extra regex for boilerplate paragraphs, and `strip_text` a regex
    for fragments to cut out of running text.
    """
    soup = BeautifulSoup(fragment if isinstance(fragment, str) else str(fragment), "lxml")
    root = soup.body or soup
    for comment in root.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for selector in drop:
        for el in root.select(selector):
            el.decompose()
    for el in root.find_all(DROP_TAGS):
        el.decompose()
    for el in root.find_all(True):
        if el.decomposed:
            continue
        marks = list(el.get("class") or []) + [el.get("id") or ""]
        if any(m and JUNK_CLASS.search(m) for m in marks):
            el.decompose()

    shown = set()  # some sites repeat each photo at several sizes; keep the first copy
    for img in root.find_all("img"):
        src = (img.get("data-src") or img.get("data-lazy-src") or img.get("data-original")
               or srcset_pick(img.get("data-srcset") or img.get("srcset")) or img.get("src") or "")
        src = urllib.parse.urljoin(base, src.strip())
        if (not src.startswith(("https://", "http://")) or re.search(r"\.svg(\?|$)|pixel|spacer|1x1", src)
                or src.split("?")[0] in shown):
            img.decompose()
            continue
        shown.add(src.split("?")[0])
        img.attrs = {"src": safe_url(src), "alt": plain_text(img.get("alt")), "loading": "lazy"}

    for a in root.find_all("a"):
        href = urllib.parse.urljoin(base, (a.get("href") or "").strip())
        if (not href.startswith(("https://", "http://")) or AFFILIATE_LINK.search(href)
                or "sponsored" in (a.get("rel") or []) or ASIDE_LINK.fullmatch(a.get_text())):
            a.unwrap()
            continue
        local = local_link(href)
        a.attrs = ({"href": local} if local else
                   {"href": safe_url(href), "target": "_blank", "rel": "noopener noreferrer"})

    for el in root.find_all(True):
        if el.decomposed or el.name in ("a", "img"):
            continue
        el.name = RENAME_TAGS.get(el.name, el.name)
        if el.name not in KEEP_TAGS:
            el.unwrap()
            continue
        keep = {k: v for k, v in el.attrs.items() if el.name in ("td", "th") and k in ("colspan", "rowspan")}
        el.attrs = keep

    root.smooth()  # merge the text pieces left behind by unwrapped tags, so asides can be matched whole
    for piece in root.find_all(string=True):
        text = INLINE_JUNK.sub("", piece)
        text = strip_text.sub("", text) if strip_text else text
        if text != piece:
            piece.replace_with(text)

    for el in root.find_all("p"):
        if re.fullmatch(r"[*•·~\s]{3,}", el.get_text()) and not el.find("img"):
            el.replace_with(soup.new_tag("hr"))  # "* * *" section breaks become a divider
            continue
        # WordPress blogs lay photos out as <p><img><br><i>caption</i></p>; make those real captions
        images = el.find_all("img")
        caption = el.get_text(" ", strip=True)
        if len(images) == 1 and len(caption) <= 200 and not el.find("a"):
            figure = soup.new_tag("figure")
            figure.append(images[0].extract())
            if caption:
                figcaption = soup.new_tag("figcaption")
                figcaption.string = caption
                figure.append(figcaption)
            el.replace_with(figure)
    for el in root.find_all(["p", "li", "h2", "h3"]):
        text = el.get_text(" ", strip=True)
        if JUNK_TEXT.match(text) or (junk_text and junk_text.search(text)):
            el.decompose()
    changed = True
    while changed:
        changed = False
        for el in root.find_all(EMPTY_CHECK):
            if not el.get_text(strip=True) and not el.find("img"):
                el.decompose()
                changed = True
    return "".join(str(c) for c in root.contents).strip()


# --------------------------------------------------------------------------- the Site interface

class Site:
    """One source site. Subclasses fill in the class attributes, front(), article() and read_path().

    Every outlet lives under its own path prefix on the one News Lite host: /<slug>/ is its front page,
    /<slug>/read/<source path> an article and, for sites with a search() method, /<slug>/search.
    """
    key = ""            # short id: "guardian"
    slug = ""           # URL prefix: "guardian"
    name = ""           # the source's name: "The Guardian"
    brand = ""          # our top-bar name: "Guardian" (shown as "Guardian Lite")
    tagline = ""        # one line for the landing page
    accent = "#c1121f"  # accent colour (light mode); dark mode gets a lighter mix
    origin = ""         # "https://www.theguardian.com"
    search = None       # optional: search(query, page) -> {"stories": [story], "more": bool}

    def __init__(self):
        self.fetcher = Fetcher()

    @property
    def home(self):
        return f"/{self.slug}/"

    def front(self):
        """{"sections": [(name, [story])]} for the front page."""
        raise NotImplementedError

    def article(self, path):
        """{"title","dek","byline","published","image","caption","body","source","kicker","related"}
        where related is [(heading, [story])]. Raise NotAnArticle for pages that can't be shown."""
        raise NotImplementedError

    def read_path(self, url):
        """The source-site path of a URL the reader can show (an article on this site), else None."""
        raise NotImplementedError

    def local_link(self, url):
        """Our link for a URL on this site that the reader can show, else None."""
        path = self.read_path(url)
        return f"/{self.slug}/read{path}" if path else None


# --------------------------------------------------------------------------- pages

CSS = """
:root{--bg:#fff;--fg:#1b1b1b;--muted:#6d6d6d;--line:#e7e7e7;--card:#f2f2f2}
@media (prefers-color-scheme:dark){:root{--bg:#111;--fg:#e9e9e9;--muted:#9b9b9b;--line:#262626;--card:#1d1d1d;
  --accent:var(--accent-dark)}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
a{color:inherit;text-decoration:none}
.bar{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:14px;height:52px;padding:0 16px;
  background:var(--bg);border-bottom:1px solid var(--line)}
.brand{font-weight:800;font-size:19px;letter-spacing:-.3px;white-space:nowrap;min-width:0;overflow:hidden;
  text-overflow:ellipsis}
.brand b{color:var(--accent)}
.back{color:var(--accent);font-weight:600;font-size:16px;padding:8px 8px 8px 0;white-space:nowrap;flex:none}
@media (max-width:360px){.bar{gap:9px}.brand{font-size:17px}.back,.nextbtn{font-size:15px}}
.spacer{flex:1}
.updated{color:var(--muted);font-size:13px;white-space:nowrap}
.icon{display:flex;flex:none;padding:8px;margin:0 -6px;color:var(--fg)}
.bar .icon:last-child{margin-right:-8px}
h1.hub{font-size:22px;margin:22px 0 14px}
.outlets{display:grid;gap:12px}
.outlet{display:flex;flex-direction:column;gap:2px;padding:16px 18px;border-radius:12px;background:var(--card);
  border-left:6px solid var(--c)}
.outlet .o-name{font-size:19px;font-weight:700}
.outlet .o-tag{color:var(--muted);font-size:14px}
@media (prefers-color-scheme:dark){.outlet{border-left-color:color-mix(in srgb,var(--c) 60%,#fff)}}
.search{display:flex;gap:8px;margin:16px 0 6px}
.search input{flex:1;min-width:0;font:inherit;font-size:17px;padding:10px 12px;border:1px solid var(--line);
  border-radius:8px;background:var(--card);color:var(--fg);-webkit-appearance:none;appearance:none}
.search input:focus{outline:2px solid var(--accent);outline-offset:-1px}
.search button{font:inherit;font-size:16px;font-weight:600;padding:0 16px;border:0;border-radius:8px;
  background:var(--accent);color:#fff}
.more{display:block;margin:18px 0 0;padding:13px;text-align:center;border-radius:8px;background:var(--card);
  font-weight:600;font-size:15px}
main{max-width:720px;margin:0 auto;padding:0 16px 48px;overflow-wrap:break-word}
.chips{display:flex;gap:8px;overflow-x:auto;padding:12px 16px;margin:0 -16px;scrollbar-width:none}
.chips::-webkit-scrollbar{display:none}
.chips a{flex:none;padding:6px 12px;border-radius:999px;background:var(--card);font-size:14px;font-weight:600}
h2.sec{font-size:20px;margin:28px 0 4px;padding-top:4px;scroll-margin-top:60px}
.chips+h2.sec,main>h2.sec:first-child{margin-top:12px}
h2.sec::before{content:"";display:inline-block;width:4px;height:17px;background:var(--accent);
  margin-right:8px;vertical-align:-2px;border-radius:2px}
.story{display:flex;gap:12px;align-items:flex-start;padding:13px 0;border-bottom:1px solid var(--line)}
.story .t{flex:1;font-size:16px;font-weight:600;line-height:1.38}
.story small{display:block;margin-top:4px;color:var(--muted);font-size:13px;font-weight:400}
.story img{flex:none;width:100px;height:75px;object-fit:cover;border-radius:6px;background:var(--card)}
.lead{display:block;padding:12px 0 14px;border-bottom:1px solid var(--line)}
.lead img{display:block;width:100%;aspect-ratio:16/9;object-fit:cover;border-radius:8px;background:var(--card)}
.lead .t{display:block;font-size:21px;font-weight:700;line-height:1.3;margin-top:10px}
.lead .s{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;
  color:var(--muted);font-size:15px;line-height:1.5;margin-top:6px}
.live{display:inline-block;background:var(--accent);color:#fff;font-size:11px;font-weight:700;
  padding:1px 6px;border-radius:3px;margin-right:6px;vertical-align:2px;letter-spacing:.4px}
a:visited .t{color:var(--muted)}
article .kicker{color:var(--accent);font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;margin-top:20px}
article h1{font-size:26px;line-height:1.25;margin:6px 0 10px;letter-spacing:-.2px}
.dek{font-size:18px;color:var(--muted);line-height:1.5;margin:0 0 10px}
.meta{color:var(--muted);font-size:14px;line-height:1.5}
.hero{margin:16px 0 4px}
.hero img{display:block;width:100%;height:auto;border-radius:8px;background:var(--card)}
.hero figcaption,.body figcaption{color:var(--muted);font-size:14px;line-height:1.45;margin-top:6px}
.body{margin-top:18px}
.body p{margin:0 0 1.05em}
.body h2,.body h3{font-size:20px;line-height:1.3;margin:1.4em 0 .5em}
.body img{display:block;max-width:100%;height:auto;border-radius:6px;margin:0 auto}
.body figure{margin:1.2em 0}
.body a{color:var(--accent);text-decoration:underline;text-underline-offset:2px}
.body blockquote{margin:1.2em 0;padding:2px 0 2px 14px;border-left:3px solid var(--line);color:var(--muted)}
.body ul,.body ol{padding-left:1.3em}
.body li{margin-bottom:.4em}
.body ul:has(> li > img),.body ul:has(> li > figure){list-style:none;padding-left:0}  /* photo galleries */
.body hr{border:0;border-top:1px solid var(--line);margin:1.8em 30%}
.body table{border-collapse:collapse;display:block;overflow-x:auto;font-size:15px;margin:1em 0}
.body td,.body th{border:1px solid var(--line);padding:6px 8px;vertical-align:top;text-align:left}
.update{border-left:2px solid var(--accent);padding:0 0 2px 14px;margin:0 0 24px}
.update .when{color:var(--accent);font-size:13px;font-weight:700}
.body .update h3{font-size:18px;margin:.15em 0 .45em}
.nextbtn{color:var(--accent);font-weight:700;font-size:16px;padding:8px 2px;white-space:nowrap;flex:none}
.upnext{display:flex;gap:12px;align-items:center;margin-top:28px;padding:14px;border-radius:10px;background:var(--card)}
.upnext .t{flex:1;font-size:16px;font-weight:700;line-height:1.35}
.upnext small{display:block;margin-bottom:4px;color:var(--accent);font-size:12px;font-weight:700;
  text-transform:uppercase;letter-spacing:.4px}
.upnext img{flex:none;width:84px;height:63px;object-fit:cover;border-radius:6px;background:var(--line)}
.upnext .arrow{flex:none;font-size:26px;line-height:1;color:var(--muted)}
.upnext+.orig{margin-top:14px}
.orig{display:block;margin-top:28px;padding:14px;text-align:center;border:1px solid var(--line);
  border-radius:8px;color:var(--muted);font-size:14px}
.err{padding:40px 0;text-align:center;color:var(--muted)}
.lock{max-width:320px;margin:12vh auto 0;text-align:center}
.lock h1{font-size:24px;margin:0 0 6px}
.lock p{color:var(--muted);font-size:15px;margin:0 0 18px}
.lock p.bad{color:var(--accent);font-weight:600}
.lock .pin{width:100%;font:inherit;font-size:28px;letter-spacing:.35em;text-align:center;padding:12px;
  border:1px solid var(--line);border-radius:10px;background:var(--card);color:var(--fg)}
.lock .pin:focus{outline:2px solid var(--accent);outline-offset:-1px}
.lock button{width:100%;margin-top:14px;padding:13px;border:0;border-radius:10px;background:var(--accent);
  color:#fff;font:inherit;font-size:17px;font-weight:700}
"""

# Go back in history (restoring the list's scroll position) when we came from this site; otherwise the
# link's href opens the outlet's front page. Note `URL` inside an inline handler means document.URL.
BACK_JS = ("if(document.referrer.indexOf(location.origin+'/')===0&&history.length>1)"
           "{history.back();return false}")

# Section chips jump without adding history entries, and a tab resumed after 30+ minutes reloads.
# When the browser reloads the list instead of restoring it, the rest puts the reader back in place
# (remembered per page, so each outlet keeps its own position).
HOME_JS = """<script>
document.querySelectorAll('.chips a').forEach(function(a){a.addEventListener('click',function(e){
var s=document.getElementById(a.hash.slice(1));if(!s)return;e.preventDefault();s.scrollIntoView();
history.replaceState(null,'',a.hash)})});
var loadedAt=Date.now();
function toLastRead(){try{var k='lite-last:'+location.pathname,p=sessionStorage.getItem(k);if(!p)return;
sessionStorage.removeItem(k);var a=document.querySelector('main a[href="'+p+'"]');if(!a)return;
var r=a.getBoundingClientRect();if(r.top<60||r.bottom>innerHeight)a.scrollIntoView({block:'center'})}catch(e){}}
addEventListener('pageshow',function(e){if(!e.persisted)return;
if(Date.now()-loadedAt>18e5)location.reload();else toLastRead()});
(function(){var k='lite-scroll:'+location.pathname,n=performance.getEntriesByType('navigation')[0];
addEventListener('pagehide',function(){sessionStorage.setItem(k,String(scrollY))});
if(n&&n.type==='back_forward'){var y=+sessionStorage.getItem(k);history.scrollRestoration='manual';
if(y)scrollTo(0,y);addEventListener('load',function(){if(y)scrollTo(0,y);toLastRead()})}})();
</script>"""

# On an article page: remember it as the outlet's last-read story, so returning to the list (possibly
# after several "Next" hops) scrolls to where the reader got to. "Next" replaces the current history
# entry, so Back always goes straight to the list.
LAST_READ_JS = "<script>try{{sessionStorage.setItem('lite-last:{home}',location.pathname)}}catch(e){{}}</script>"
NEXT_JS = "location.replace(this.href);return false"

SEARCH_ICON = ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
               'stroke-linecap="round"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m20 20-4.8-4.8"/></svg>')
OUTLETS_ICON = ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
                'stroke-linejoin="round"><rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/>'
                '<rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/>'
                '<rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/></svg>')
HUB_ACCENT = "#2f3b52"


def page_html(site, title, content, back=False, right="", show_search=True):
    """The shell around every page. `site` is the outlet (None for the landing page and hub-level pages)."""
    esc = html.escape
    accent = site.accent if site else HUB_ACCENT
    home = site.home if site else "/"
    back_link = f'<a class="back" href="{home}" onclick="{BACK_JS}">‹ Back</a>' if back else ""
    brand = f"{esc(site.brand)} <b>Lite</b>" if site else "News <b>Lite</b>"
    tools = right
    if site and site.search and show_search:
        tools += f'<a class="icon" href="{home}search" aria-label="Search {esc(site.name)}">{SEARCH_ICON}</a>'
    if site:
        tools += f'<a class="icon" href="/" aria-label="All news outlets">{OUTLETS_ICON}</a>'
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="referrer" content="same-origin">
<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#111111" media="(prefers-color-scheme: dark)">
<title>{esc(title)}</title>
<style>:root{{--accent:{accent};--accent-dark:color-mix(in srgb,{accent} 55%,#fff)}}{CSS}</style>
<script>addEventListener('error',function(e){{if(e.target.tagName==='IMG')e.target.style.display='none'}},true)</script>
</head><body>
<div class="bar">{back_link}<a class="brand" href="{home}">{brand}</a><span class="spacer"></span>{tools}</div>
<main>{content}</main>
</body></html>"""


def anchor(name):
    return "s-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def story_row(st, note_date="%b %d"):
    esc = html.escape
    live = '<span class="live">LIVE</span>' if st["live"] else ""
    note = " · ".join(x for x in (st.get("kicker"), format_time(st.get("published"), note_date)) if x)
    note = f"<small>{esc(note)}</small>" if note else ""
    img = f'<img src="{esc(st["image"])}" alt="" loading="lazy">' if st["image"] else ""
    return f'<a class="story" href="{esc(st["link"])}"><span class="t">{live}{esc(st["title"])}{note}</span>{img}</a>'


def render_landing(sites):
    esc = html.escape
    cards = "".join(
        f'<a class="outlet" href="{s.home}" style="--c:{s.accent}">'
        f'<span class="o-name">{esc(s.name)}</span><span class="o-tag">{esc(s.tagline)}</span></a>'
        for s in sites)
    return page_html(None, "News Lite", f'<h1 class="hub">Choose a news source</h1><nav class="outlets">{cards}</nav>')


def render_front(site, front, fetched):
    esc = html.escape
    sections = front["sections"]
    parts = []
    if len(sections) > 1:
        parts.append('<nav class="chips">' + "".join(f'<a href="#{anchor(n)}">{esc(n)}</a>' for n, _ in sections)
                     + "</nav>")
    for s_index, (name, stories) in enumerate(sections):
        parts.append(f'<h2 class="sec" id="{anchor(name)}">{esc(name)}</h2>')
        for i, st in enumerate(stories):
            if s_index == 0 and i == 0:
                live = '<span class="live">LIVE</span>' if st["live"] else ""
                img = f'<img src="{esc(st.get("lead_image") or st["image"])}" alt="">' if st["image"] else ""
                summary = f'<span class="s">{esc(st["summary"])}</span>' if st["summary"] else ""
                parts.append(f'<a class="lead" href="{esc(st["link"])}">{img}'
                             f'<span class="t">{live}{esc(st["title"])}</span>{summary}</a>')
            else:
                parts.append(story_row(st))
    parts.append(HOME_JS)
    updated = datetime.fromtimestamp(fetched).strftime("%I:%M %p").lstrip("0")
    return page_html(site, f"{site.brand} Lite", "".join(parts), right=f'<span class="updated">Updated {updated}</span>')


def render_article(site, a, up_next=None):
    """`up_next` is (section name, story) for the story after this one on the outlet's front page."""
    esc = html.escape
    meta = " · ".join(x for x in (a.get("byline"), format_time(a.get("published"))) if x)
    parts = ["<article>"]
    if a.get("kicker"):
        parts.append(f'<div class="kicker">{esc(a["kicker"])}</div>')
    parts.append(f'<h1>{esc(a["title"])}</h1>')
    if a.get("dek"):
        parts.append(f'<p class="dek">{esc(a["dek"])}</p>')
    if meta:
        parts.append(f'<div class="meta">{esc(meta)}</div>')
    if a.get("image"):
        caption = f'<figcaption>{esc(a["caption"])}</figcaption>' if a.get("caption") else ""
        parts.append(f'<figure class="hero"><img src="{esc(safe_url(a["image"]))}" alt="">{caption}</figure>')
    parts.append(f'<div class="body">{a["body"]}</div>')
    next_button = ""
    if up_next:
        section, nxt = up_next
        img = f'<img src="{esc(nxt["image"])}" alt="" loading="lazy">' if nxt["image"] else ""
        parts.append(f'<a class="upnext" href="{esc(nxt["link"])}" onclick="{NEXT_JS}">'
                     f'<span class="t"><small>Up next · {esc(section)}</small>{esc(nxt["title"])}</span>{img}'
                     f'<span class="arrow" aria-hidden="true">›</span></a>')
        next_button = f'<a class="nextbtn" href="{esc(nxt["link"])}" onclick="{NEXT_JS}">Next ›</a>'
    parts.append(f'<a class="orig" href="{esc(a["source"])}" target="_blank" rel="noopener noreferrer">'
                 f'Open original on {esc(site.name)} ↗</a>')
    parts.append("</article>")
    for heading, stories in a.get("related") or []:
        parts.append(f'<h2 class="sec">{esc(heading)}</h2>')
        parts.extend(story_row(st) for st in stories)
    parts.append(LAST_READ_JS.format(home=site.home))
    return page_html(site, a["title"], "".join(parts), back=True, right=next_button)


def render_search(site, query, page=1, results=None):
    esc = html.escape
    autofocus = "" if query else " autofocus"
    parts = [f'<form class="search" action="{site.home}search" method="get" role="search">'
             f'<input type="search" name="q" value="{esc(query)}" placeholder="Search {esc(site.name)}"'
             f' aria-label="Search {esc(site.name)}" enterkeyhint="search" autocomplete="off"{autofocus}>'
             f'<button type="submit">Search</button></form>']
    if results is not None:
        if not results["stories"]:
            parts.append(f'<p class="err">No {"more " if page > 1 else ""}stories found for “{esc(query)}”.</p>')
        parts.extend(story_row(st, "%b %d, %Y") for st in results["stories"])
        if results["more"]:
            more = f"{site.home}search?" + urllib.parse.urlencode({"q": query, "page": page + 1})
            parts.append(f'<a class="more" href="{esc(more)}">More results ›</a>')
    return page_html(site, f"{query} · Search" if query else "Search", "".join(parts), back=True, show_search=False)


def render_error(site, message, original=None):
    link = (f'<p><a class="orig" href="{html.escape(original)}" target="_blank" rel="noopener noreferrer">'
            f'Try the original page ↗</a></p>') if original else ""
    title = f"{site.brand} Lite" if site else "News Lite"
    return page_html(site, title, f'<div class="err"><p>{html.escape(message)}</p>{link}</div>', back=True)


def render_pin(next_path, message=""):
    esc = html.escape
    note = (f'<p class="bad">{esc(message)}</p>' if message
            else "<p>Enter it once and this device will remember it.</p>")
    return page_html(None, "News Lite", (
        f'<form class="lock" method="post" action="/unlock"><h1>Enter PIN</h1>{note}'
        f'<input type="hidden" name="next" value="{esc(next_path)}">'
        f'<input class="pin" type="password" name="pin" inputmode="numeric" pattern="[0-9]*" maxlength="12"'
        f' autocomplete="off" aria-label="PIN" required autofocus>'
        f'<button type="submit">Unlock</button></form>'))


# --------------------------------------------------------------------------- PIN lock

# The PIN and cookie-signing key live here, kept out of git: {"pin": "...", "cookie_key": "<generated>"}
SETTINGS_FILE = os.path.join(ROOT, "settings.local.json")
AUTH_COOKIE = "lite_auth"
AUTH_COOKIE_DAYS = 400          # the longest browsers will keep a cookie
PIN_FAILS_PER_CLIENT = 5        # wrong PINs allowed from one address...
PIN_FAILS_WINDOW = 15 * 60      # ...per this many seconds
PIN_FAILS_PER_HOUR = 30         # and from everyone combined


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            settings = json.load(f)
    except FileNotFoundError:
        settings = {}
    if not settings.get("cookie_key"):
        settings["cookie_key"] = os.urandom(32).hex()
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    return settings


_settings = load_settings()
PIN = str(os.environ.get("NEWS_LITE_PIN") or _settings.get("pin") or "")
# The cookie holds a signature over the PIN, so changing the PIN signs every device out.
AUTH_TOKEN = hmac.new(bytes.fromhex(_settings["cookie_key"]), f"news-lite-pin:{PIN}".encode(),
                      hashlib.sha256).hexdigest()
_pin_failures = {}  # client address (or "*" for everyone) -> times of recent wrong PINs
_pin_lock = threading.Lock()


def _recent_failures(key, window, now):
    times = _pin_failures.get(key)
    while times and now - times[0] > window:
        times.popleft()
    if not times:
        _pin_failures.pop(key, None)
        return 0
    return len(times)


def pin_locked_out(client):
    now = time.monotonic()
    with _pin_lock:
        return (_recent_failures(client, PIN_FAILS_WINDOW, now) >= PIN_FAILS_PER_CLIENT
                or _recent_failures("*", 3600, now) >= PIN_FAILS_PER_HOUR)


def record_pin_failure(client):
    now = time.monotonic()
    with _pin_lock:
        for key in (client, "*"):
            _pin_failures.setdefault(key, collections.deque()).append(now)


def safe_next(target):
    """Where to go after unlocking: only a path on this site (no open redirect, no header injection)."""
    return target if re.fullmatch(r"/(?![/\\])[^\x00-\x1f\x7f]*", target or "") else "/"


# --------------------------------------------------------------------------- server

LIVE_PATH = re.compile(r"/live(?:blog)?/|/live-")


def make_handler(sites):
    """One handler for the whole hub: "/" lists the outlets, "/<slug>/..." belongs to that outlet."""
    by_slug = {site.slug: site for site in sites}
    caches = {site.slug: Cache() for site in sites}

    class Handler(BaseHTTPRequestHandler):
        server_version = "NewsLite/1.0"

        def log_request(self, code="-", size="-"):
            # Caddy keeps the access log; only note failures here so this log doesn't grow forever.
            if str(getattr(code, "value", code)).startswith(("4", "5")):
                super().log_request(code, size)

        def client_ip(self):
            # Behind Caddy the real client address is the last X-Forwarded-For entry.
            return self.headers.get("X-Forwarded-For", "").split(",")[-1].strip() or self.client_address[0]

        def is_unlocked(self):
            if not PIN:
                return True
            cookies = http.cookies.SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except http.cookies.CookieError:
                return False
            morsel = cookies.get(AUTH_COOKIE)
            return morsel is not None and hmac.compare_digest(morsel.value, AUTH_TOKEN)

        def do_POST(self):
            if urllib.parse.urlsplit(self.path).path != "/unlock":
                return self.send_html(render_error(None, "Page not found."), 404)
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= 4096:
                return self.send_html(render_error(None, "Bad request."), 400)
            form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            next_path = safe_next(form.get("next", ["/"])[0])
            client = self.client_ip()
            if pin_locked_out(client):
                return self.send_html(render_pin(next_path, "Too many wrong PINs. Try again in 15 minutes."), 429)
            entered = form.get("pin", [""])[0].strip()
            if PIN and hmac.compare_digest(entered.encode(), PIN.encode()):
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                return self.send_body(b"", "text/plain", 303, extra_headers={
                    "Location": next_path,
                    "Set-Cookie": f"{AUTH_COOKIE}={AUTH_TOKEN}; Max-Age={AUTH_COOKIE_DAYS * 86400}; "
                                  f"Path=/; HttpOnly; SameSite=Lax{secure}"})
            record_pin_failure(client)
            self.log_error("wrong PIN from %s", client)
            self.send_html(render_pin(next_path, "Wrong PIN. Try again."), 401)

        def do_HEAD(self):
            self.head_only = True
            self.do_GET()

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            path = url.path
            if path == "/robots.txt":
                return self.send_body(b"User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8", max_age=86400)
            if path == "/favicon.ico":
                return self.send_body(b"", "image/x-icon", 204, max_age=86400)
            if not self.is_unlocked():
                return self.send_html(render_pin(safe_next(self.path)), 401)
            if path == "/":
                return self.send_html(render_landing(sites), max_age=300)
            if path == "/unlock":
                return self.redirect("/")

            slug, _, rest = path.lstrip("/").partition("/")
            site = by_slug.get(slug)
            if site is None:
                return self.send_html(render_error(None, "Page not found."), 404)
            if path == f"/{slug}":
                return self.redirect(site.home)
            cache = caches[slug]
            rest = "/" + rest
            if rest == "/":
                return self.respond(site, lambda: self.front_page(site, cache), 60,
                                    "Couldn't load the front page. Pull to refresh.")
            if rest.startswith("/read/"):
                source_path = rest[len("/read"):]
                original = site.origin + source_path
                if not site.read_path(original):
                    return self.send_html(render_error(site, "That link isn't supported.", original), 404)
                live = bool(LIVE_PATH.search(source_path))
                return self.respond(
                    site, lambda: render_article(site, cache.get("a:" + source_path, LIVE_TTL if live else ARTICLE_TTL,
                                                                 lambda: site.article(source_path)),
                                                 self.up_next(site, cache, source_path)),
                    30 if live else 600, "Couldn't load this article.", original)
            if rest == "/search" and site.search:
                return self.search_page(site, cache, urllib.parse.parse_qs(url.query))
            self.send_html(render_error(site, "Page not found."), 404)

        def front_data(self, site, cache):
            return cache.get("front", FRONT_TTL, lambda: {"front": site.front(), "fetched": time.time()})

        def front_page(self, site, cache):
            data = self.front_data(site, cache)
            return render_front(site, data["front"], data["fetched"])

        def up_next(self, site, cache, source_path):
            """(section, story) after this article in the outlet's front-page order, or None when the article
            isn't on the front page (opened from search, a related list or an in-article link)."""
            try:
                sections = self.front_data(site, cache)["front"]["sections"]
            except Exception:
                return None  # the article is still worth showing without it
            here = site.local_link(site.origin + source_path)
            order = [(name, st) for name, stories in sections for st in stories]
            for i, (_, st) in enumerate(order):
                if st["link"] == here:
                    return order[i + 1] if i + 1 < len(order) else None
            return None

        def search_page(self, site, cache, params):
            # "/" would change the meaning of search paths like TOI's /topic/<query>, so it's a word break
            query = " ".join(params.get("q", [""])[0].replace("/", " ").split())[:80]
            try:
                page = min(max(int(params.get("page", ["1"])[0]), 1), 50)
            except ValueError:
                page = 1
            if not query:
                return self.send_html(render_search(site, ""))
            self.respond(site, lambda: render_search(site, query, page, cache.get(
                f"s:{page}:{query.lower()}", FRONT_TTL, lambda: site.search(query, page))),
                300, "Search isn't working right now. Try again in a moment.")

        def respond(self, site, build, max_age, error, original=None):
            try:
                body = build()
            except UpstreamBusy:
                return self.send_html(render_error(site, "Too many requests right now. Try again in a minute."), 429)
            except NotAnArticle:
                return self.send_html(render_error(
                    site, f"This link goes to a {site.name} topic or product page, which the reader doesn't show.",
                    original), 404)
            except urllib.error.HTTPError as exc:
                if exc.code in (404, 410):
                    return self.send_html(render_error(site, "This story isn't available anymore.", original), 404)
                self.log_error("%s failed: %r", self.path, exc)
                return self.send_html(render_error(site, error, original), 502)
            except Exception as exc:
                self.log_error("%s failed: %r", self.path, exc)
                return self.send_html(render_error(site, error, original), 502)
            self.send_html(body, max_age=max_age)

        def redirect(self, location):
            self.send_body(b"", "text/plain", 303, extra_headers={"Location": location})

        def send_html(self, body, status=200, max_age=0):
            self.send_body(body.encode("utf-8"), "text/html; charset=utf-8", status, max_age)

        def send_body(self, data, content_type, status=200, max_age=0, extra_headers=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            # A short private cache lets the browser restore the list (and scroll position) instantly on Back;
            # the PIN page and redirects are never stored, so unlocking always shows the real page.
            self.send_header("Cache-Control", "no-store" if status in (303, 401, 429) else
                             f"private, max-age={max_age}" if max_age else "no-cache")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; img-src https: http: data:; style-src 'unsafe-inline'; "
                             "script-src 'unsafe-inline'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Robots-Tag", "noindex, nofollow")  # personal mirror; keep it out of search engines
            if status == 429:
                self.send_header("Retry-After", "60")
            self.end_headers()
            if not getattr(self, "head_only", False):
                self.wfile.write(data)

    return Handler


def serve(sites, host, port):
    """Run the hub (landing page plus every outlet under /<slug>/) until interrupted."""
    if sys.stderr is None:  # pythonw with nowhere to write
        sys.stderr = open(os.devnull, "w")
    server = ThreadingHTTPServer((host, port), make_handler(sites))
    server.daemon_threads = True
    print(f"News Lite on http://{host}:{port}/ with {', '.join('/' + s.slug + '/' for s in sites)} "
          f"(PIN lock {'on' if PIN else 'OFF'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
