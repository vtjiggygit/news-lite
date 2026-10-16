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
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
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


class NotAvailable(Exception):
    """The reader can't get this article; the message says why, and the page links to the original."""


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

    def get(self, url, accept="text/html,application/xhtml+xml", headers=None):
        self._spend()
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip", "Accept-Language": "en-US,en;q=0.9",
            **(headers or {})})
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
        self.put(key, value)
        return value

    def peek(self, key):
        """(time stored, value) without loading anything, or None."""
        with self.lock:
            return self.items.get(key)

    def put(self, key, value, stored=None):
        with self.lock:
            self.items[key] = (stored or time.time(), value)
            if len(self.items) > self.limit:
                for old in sorted(self.items, key=lambda k: self.items[k][0])[: self.limit // 4]:
                    del self.items[old]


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

    Candidates are matched as "URL <n>w" followed by a comma or the end, rather than split on commas or
    spaces, because image URLs can themselves contain commas (WordPress: ?resize=300,169) and spaces
    (a screenshot named "... 2.12.57 PM-768x465.png").
    """
    candidates = re.findall(r"\s*(.+?)\s+(\d+)w\s*(?:,|$)", srcset or "")
    if not candidates:
        first = (srcset or "").strip().split()
        return first[0] if first else None
    return min(candidates, key=lambda c: abs(int(c[1]) - target))[0].lstrip(",")


SIZE_SEGMENT = re.compile(r"-?\d[\w-]*")  # folders that are sizes or dates: "2026", "932", "-728x314", "-1200w5"
SIZE_SUFFIX = re.compile(r"(?:[-_]\d+x\d+|[-_]scaled|@\dx)+$")


def image_key(url):
    """What identifies a photo whatever size it is served at: its file name without size suffixes or
    extensions, plus the nearest folder that isn't a size or a date ("uploads/stolen-excavator")."""
    segments = [seg for seg in urllib.parse.unquote(urllib.parse.urlsplit(url or "").path).lower().split("/") if seg]
    if not segments:
        return url or ""
    stem = SIZE_SUFFIX.sub("", re.sub(r"(?:\.(?:jpe?g|png|webp|gif|avif))+$", "", segments[-1]))
    folders = [seg for seg in segments[:-1] if not SIZE_SEGMENT.fullmatch(seg)]
    return "/".join(folders[-1:] + [stem])


def without_repeated_lead(body, image):
    """(body, caption): the body without its copy of the lead photo (whose caption comes back with it)."""
    if not image or "<img" not in body:
        return body, ""
    soup = BeautifulSoup(body, "lxml")
    key = image_key(image)
    for img in soup.find_all("img"):
        if image_key(img.get("src")) == key:
            figure = img.find_parent("figure")
            caption = figure.find("figcaption") if figure else None
            text = caption.get_text(" ", strip=True) if caption else ""
            (figure or img).decompose()
            root = soup.body or soup
            return "".join(str(c) for c in root.contents), text
    return body, ""


def safe_url(url):
    """Percent-encode spaces and non-ASCII characters (e.g. a "©" in an image file name)."""
    return re.sub(r"[^\x21-\x7e]", lambda m: urllib.parse.quote(m.group(0)), url or "")


def story(title, link, image="", summary="", published=None, live=False, kicker=""):
    return {"title": plain_text(title), "link": link, "image": safe_url(image), "summary": plain_text(summary),
            "published": published, "live": live, "kicker": plain_text(kicker)}


def img_url(img, width=400, base=""):
    """The best URL for an <img> (lazy-loading attributes first), made absolute against `base`, or ""."""
    if img is None:
        return ""
    url = (img.get("data-src") or img.get("data-lazy-src") or img.get("data-original")
           or img.get("data-image-loader")
           or srcset_pick(img.get("data-srcset") or img.get("srcset"), width) or img.get("src") or "").strip()
    url = urllib.parse.urljoin(base, url) if base and url and not url.startswith("data:") else url
    return url if url.startswith("https://") else ""


# The position number some "most read" lists put inside each link: "2 , US sets new demands..."
RANK_PREFIX = re.compile(r"^\d{1,2}\s*,\s+")


def link_stories(root, local_link, min_title=20, skip=(), base=""):
    """Stories for the article links under `root`, in page order, for pages without structured data.

    Each story's title is the longest text of the links to it; its card is the largest ancestor of a link
    that doesn't also hold links to other articles, and gives the image, time and summary. `skip` lists
    elements (e.g. menus) whose links are ignored; `base` resolves relative image URLs.
    """
    order, found = [], {}
    for a in root.find_all("a", href=True):
        link = local_link(a["href"])
        if not link or any(s in a.parents for s in skip):
            continue
        if link not in found:
            order.append(link)
            found[link] = {"title": "", "anchors": []}
        found[link]["anchors"].append(a)
        heading = a.find(["h1", "h2", "h3", "h4", "h5"])  # cards whose link also wraps the summary
        text = RANK_PREFIX.sub("", (heading or a).get_text(" ", strip=True))
        if len(text) > len(found[link]["title"]):
            found[link]["title"] = text

    def card(a, link):
        best = a
        for parent in list(a.parents)[:5]:
            others = {local_link(x["href"]) for x in parent.find_all("a", href=True)} - {None, link}
            if others:
                break
            best = parent
        return best

    stories, titles = [], set()
    for link in order:
        entry = found[link]
        title_key = re.sub(r"\W+", " ", entry["title"].lower()).strip()
        if len(entry["title"]) < min_title or title_key in titles:
            continue  # too short to be a headline, or the same story under a second URL
        titles.add(title_key)
        image, published, summary = "", None, ""
        for a in entry["anchors"]:
            box = card(a, link)
            image = image or img_url(box.find("img"), base=base)
            time_el = box.find("time")
            published = published or (parse_time(time_el.get("datetime")) if time_el else None)
            if not summary:
                para = box.find("p")
                text = para.get_text(" ", strip=True) if para else ""
                summary = text if text != entry["title"] else ""
        st = story(entry["title"], link, image=image, summary=summary, published=published)
        st["lead_image"] = image
        stories.append(st)
    return stories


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
                            r"[?&]utm_|/oc/\d|onemileatatime\.com/go/|/#Goto$", re.I)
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

    shown = set()  # some sites repeat each photo at several sizes; keep the first copy (see image_key)
    for img in root.find_all("img"):
        src = (img.get("data-src") or img.get("data-lazy-src") or img.get("data-original")
               or img.get("data-image-loader")
               or srcset_pick(img.get("data-srcset") or img.get("srcset")) or img.get("src") or "")
        src = urllib.parse.urljoin(base, src.strip())
        if (not src.startswith(("https://", "http://")) or re.search(r"\.svg(\?|$)|pixel|spacer|1x1|placeholder", src)
                or image_key(src) in shown):
            img.decompose()
            continue
        shown.add(image_key(src))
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
    for figure in root.find_all("figure"):
        if not figure.find("img"):
            figure.decompose()  # a caption whose video or embed was removed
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
    group = "News"      # landing-page heading the outlet is listed under
    hidden = False      # True for readers that aren't outlets (the general reader): not listed, no feed or search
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

    def original(self, source_path):
        """The article's address on its own site, from the path after /<slug>/read."""
        return self.origin + source_path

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
.bar .hubsearch{margin-left:-6px}
h1.hub{font-size:22px;margin:22px 0 14px}
.grp{margin:22px 0 10px;color:var(--muted);font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:.6px}
.hubhead+.grp{margin-top:6px}
.outlets{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}
.outlet{display:flex;flex-direction:column;gap:3px;padding:13px 14px;border-radius:12px;background:var(--card);
  border-left:5px solid var(--c)}
.outlet .o-name{font-size:17px;font-weight:700;line-height:1.25}
.outlet .o-tag{color:var(--muted);font-size:13px;line-height:1.35}
@media (prefers-color-scheme:dark){.outlet{border-left-color:color-mix(in srgb,var(--c) 60%,#fff)}}
.hubhead{display:flex;align-items:center;justify-content:space-between;gap:12px}
.switch{display:flex;align-items:center;gap:8px;flex:none;padding:8px 0;color:var(--muted);font-size:14px;font-weight:600}
.switch i{position:relative;width:42px;height:26px;border-radius:13px;background:var(--line);transition:background .15s}
.switch i::after{content:"";position:absolute;top:3px;left:3px;width:20px;height:20px;border-radius:50%;
  background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.35);transition:left .15s}
.switch.on{color:var(--fg)}
.switch.on i{background:var(--accent)}
.switch.on i::after{left:19px}
@media (prefers-color-scheme:dark){.switch i{background:#444}.switch.on i{background:var(--accent)}}
.quick{display:flex;flex-wrap:wrap;gap:8px;padding:0 0 8px}
.quick a,.quick button{display:flex;align-items:center;gap:6px;flex:none;height:36px;padding:0 13px 0 11px;
  border:0;border-radius:999px;background:var(--card);color:var(--fg);font:inherit;font-size:14px;font-weight:600;
  cursor:pointer}
.quick a::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--c)}
.quick a.pinned::before{content:"★";width:auto;height:auto;border-radius:0;background:none;color:var(--c);font-size:13px}
.quick .all{background:var(--fg);color:var(--bg)}
.quick .all svg{width:16px;height:16px}
.quick .grp-btn{background:none;border:1px solid var(--line);color:var(--muted)}
.sheet{width:100%;max-width:560px;height:100%;max-height:100%;margin:0 auto;padding:0;border:0;
  background:var(--bg);color:var(--fg)}
.sheet::backdrop{background:rgba(0,0,0,.45)}
@media (min-width:600px){.sheet{height:auto;max-height:84vh;margin-top:6vh;border-radius:16px}}
.sheet[open]{display:flex;flex-direction:column}
.sh-head{display:flex;gap:8px;align-items:center;padding:12px 14px;border-bottom:1px solid var(--line)}
.sh-head input{flex:1;min-width:0;height:44px;padding:0 14px;border:0;border-radius:22px;background:var(--card);
  color:var(--fg);font:inherit;font-size:17px;-webkit-appearance:none;appearance:none}
.sh-head input:focus{outline:2px solid var(--accent);outline-offset:-2px}
.sh-x{flex:none;width:44px;height:44px;border:0;border-radius:50%;background:none;color:var(--fg);font-size:22px;cursor:pointer}
.sh-body{flex:1;overflow-y:auto;padding:4px 14px 24px;-webkit-overflow-scrolling:touch;overscroll-behavior:contain}
.sh-home{display:flex;align-items:center;gap:10px;margin:10px 0 2px;padding:12px;border-radius:12px;background:var(--card);
  font-weight:700}
.sh-body h3{margin:18px 0 6px;color:var(--muted);font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.6px}
.sh-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:0 12px}
.sh-row{display:flex;align-items:center;border-bottom:1px solid var(--line)}
.sh-row a{flex:1;min-width:0;display:flex;align-items:center;gap:12px;padding:11px 0}
.sh-row a i{flex:none;width:34px;height:34px;border-radius:9px;background:var(--c);color:#fff;font:700 16px/34px
  -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-style:normal;text-align:center}
.sh-row b{display:block;font-size:16px;line-height:1.25}
.sh-row small{display:block;color:var(--muted);font-size:13px;line-height:1.3;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis}
.sh-row a span{min-width:0}
.sh-row .pin{flex:none;width:44px;height:44px;border:0;background:none;color:var(--muted);font-size:21px;cursor:pointer}
.sh-row .pin[aria-pressed=true]{color:#e8a200}
.sh-row.here a b::after{content:" · you\u2019re here";color:var(--muted);font-weight:400;font-size:13px}
.sh-none{color:var(--muted);text-align:center;padding:30px 0}
.sh-tip{color:var(--muted);font-size:13px;margin:14px 0 0}
.fitem{display:flex;gap:14px;align-items:flex-start;padding:16px 0;border-bottom:1px solid var(--line)}
.fitem .fx{flex:1;min-width:0}
.fitem .src{display:flex;align-items:center;gap:7px;font-size:13px;margin-bottom:6px}
.fitem .src i{flex:none;width:18px;height:18px;border-radius:4px;background:var(--c);color:#fff;font:700 11px/18px
  -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-style:normal;text-align:center}
.fitem .t{display:block;font-size:18px;font-weight:600;line-height:1.33}
.fitem small{display:block;margin-top:8px;color:var(--muted);font-size:13px}
.fitem>img{flex:none;width:104px;height:104px;object-fit:cover;border-radius:12px;background:var(--card)}
.fitem.big{display:block}
.fitem.big>img{display:block;width:100%;height:auto;aspect-ratio:16/9;margin-bottom:12px}
.fitem.big .t{font-size:21px;font-weight:700;line-height:1.3}
.fitem .s{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;
  color:var(--muted);font-size:15px;line-height:1.45;margin-top:6px}
.fitem.new .src::after{content:"NEW";margin-left:2px;padding:1px 6px;border-radius:3px;background:var(--accent);
  color:#fff;font-size:10px;font-weight:700;letter-spacing:.4px}
a.fitem:visited .t{color:var(--muted)}
.fnote{color:var(--muted);font-size:13px;text-align:center;margin-top:18px}
@media (max-width:360px){.fitem>img{width:84px;height:84px}.fitem .t{font-size:17px}}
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
sessionStorage.removeItem(k);var q='main a[href="'+p+'"]',a=document.querySelector(q);
if(!a&&window.feedMore){feedMore();a=document.querySelector(q)}if(!a)return;
var r=a.getBoundingClientRect();if(r.top<60||r.bottom>innerHeight)a.scrollIntoView({block:'center'})}catch(e){}}
addEventListener('pageshow',function(e){if(!e.persisted)return;
if(Date.now()-loadedAt>18e5)location.reload();else toLastRead()});
(function(){var k='lite-scroll:'+location.pathname,n=performance.getEntriesByType('navigation')[0];
addEventListener('pagehide',function(){sessionStorage.setItem(k,String(scrollY))});
if(n&&n.type==='back_forward'){var y=+sessionStorage.getItem(k);history.scrollRestoration='manual';
if(y&&window.feedMore)feedMore();
if(y)scrollTo(0,y);addEventListener('load',function(){if(y)scrollTo(0,y);toLastRead()})}})();
</script>"""

# On an article page: remember it as the outlet's last-read story, so returning to the list (possibly
# after several "Next" hops) scrolls to where the reader got to. "Next" replaces the current history
# entry, so Back always goes straight to the list.
LAST_READ_JS = ("<script>try{{sessionStorage.setItem('lite-last:{home}',location.pathname+location.search)}}"
                "catch(e){{}}</script>")
NEXT_JS = "location.replace(this.href);return false"

SEARCH_ICON = ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
               'stroke-linecap="round"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m20 20-4.8-4.8"/></svg>')
OUTLETS_ICON = ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
                'stroke-linejoin="round"><rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/>'
                '<rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/>'
                '<rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/></svg>')
HUB_ACCENT = "#2f3b52"

# The listed outlets, for the sources sheet on every page (filled in by make_handler).
OUTLETS = []
_sheet_cache = {}


def sources_sheet():
    """The "All sources" sheet: find-as-you-type, pinned and recently opened outlets, then every outlet by group.
    Opened by the grid button in the top bar and the feed's "All sources" button."""
    key = tuple(s.slug for s in OUTLETS)
    if key in _sheet_cache:
        return _sheet_cache[key]
    esc = html.escape
    groups = {}
    for site in OUTLETS:
        groups.setdefault(site.group, []).append(site)
    parts = ['<dialog id="srcsheet" class="sheet" aria-label="News sources"><div class="sh-head">'
             '<input type="search" id="srcq" placeholder="Find a news source" autocomplete="off" enterkeyhint="go" '
             'aria-label="Find a news source"><button class="sh-x" type="button" aria-label="Close">✕</button></div>'
             '<div class="sh-body"><a class="sh-home" href="/">🏠 Home <span class="o-tag" style="font-weight:400;'
             'color:var(--muted)">· every outlet’s top stories</span></a>'
             '<section id="sh-pins" hidden><h3>Pinned</h3><div class="sh-list"></div></section>'
             '<section id="sh-recent" hidden><h3>Recently opened</h3><div class="sh-list"></div></section>']
    for group, members in groups.items():
        parts.append(f'<section class="sh-grp" data-g="{esc(group)}"><h3>{esc(group)}</h3><div class="sh-list">')
        for site in members:
            words = " ".join({site.name, site.brand, site.slug, site.tagline, site.group}).lower()
            parts.append(f'<div class="sh-row" data-slug="{esc(site.slug)}" data-words="{esc(words)}">'
                         f'<a href="{site.home}" style="--c:{site.accent}"><i aria-hidden="true">{esc(site.brand[0])}</i>'
                         f'<span><b>{esc(site.name)}</b><small>{esc(site.tagline)}</small></span></a>'
                         f'<button class="pin" type="button" aria-pressed="false" aria-label="Pin {esc(site.name)}">☆</button></div>')
        parts.append('</div></section>')
    parts.append('<p class="sh-none" hidden>No news source matches that.</p>'
                 '<p class="sh-tip">Tap ☆ to pin an outlet: pinned outlets come first here and on the feed.</p></div></dialog>')
    _sheet_cache.clear()
    _sheet_cache[key] = "".join(parts)
    return _sheet_cache[key]


# Pinned outlets (localStorage "lite-pins") and recently opened ones ("lite-recent", newest first) are kept on
# this device. The sheet is a <dialog> with its own history entry, so the phone's Back button closes it; a
# link chosen in it first takes that entry back off, so Back from the outlet returns to this page.
SOURCES_JS = """<script>(function(){
var d=document.getElementById('srcsheet');if(!d)return;
function load(k){try{return JSON.parse(localStorage.getItem(k)||'[]')}catch(e){return[]}}
function save(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}
var here=document.body.getAttribute('data-outlet');
if(here){var r=load('lite-recent').filter(function(x){return x!==here});r.unshift(here);save('lite-recent',r.slice(0,8))}
var rows={};[].forEach.call(d.querySelectorAll('.sh-grp .sh-row'),function(el){rows[el.getAttribute('data-slug')]=el});
function fill(id,slugs){var sec=document.getElementById(id),list=sec.querySelector('.sh-list');list.innerHTML='';
slugs.forEach(function(s){if(rows[s])list.appendChild(rows[s].cloneNode(true))});sec.hidden=!list.children.length}
function draw(){var pins=load('lite-pins').filter(function(s){return rows[s]});
var recent=load('lite-recent').filter(function(s){return rows[s]&&pins.indexOf(s)<0}).slice(0,5);
fill('sh-pins',pins);fill('sh-recent',recent);
[].forEach.call(d.querySelectorAll('.sh-row'),function(el){var s=el.getAttribute('data-slug'),on=pins.indexOf(s)>=0,b=el.querySelector('.pin');
b.setAttribute('aria-pressed',on);b.textContent=on?'★':'☆';b.setAttribute('aria-label',(on?'Unpin ':'Pin ')+el.querySelector('b').textContent);
el.classList.toggle('here',s===here)});
var q=document.getElementById('quick-mine');
if(q){q.innerHTML='';pins.concat(recent.slice(0,Math.max(0,8-pins.length))).forEach(function(s){var a=rows[s].querySelector('a'),c=document.createElement('a');
c.href=a.getAttribute('href');c.style.cssText=a.style.cssText;c.textContent=a.querySelector('b').textContent;
if(pins.indexOf(s)>=0)c.className='pinned';q.appendChild(c)})}}
draw();
var input=document.getElementById('srcq'),none=d.querySelector('.sh-none');
function filter(){var t=input.value.trim().toLowerCase(),any=false;
[].forEach.call(d.querySelectorAll('.sh-grp'),function(g){var n=0;[].forEach.call(g.querySelectorAll('.sh-row'),function(el){
var ok=!t||el.getAttribute('data-words').indexOf(t)>=0;el.hidden=!ok;if(ok)n++});g.hidden=!n;if(n)any=true});
document.getElementById('sh-pins').hidden=!!t||!d.querySelector('#sh-pins .sh-row');
document.getElementById('sh-recent').hidden=!!t||!d.querySelector('#sh-recent .sh-row');
d.querySelector('.sh-home').hidden=!!t;d.querySelector('.sh-tip').hidden=!!t;none.hidden=any}
input.addEventListener('input',filter);
var pending=null,opened=false;
function open(group){if(d.open)return;d.showModal();opened=true;history.pushState({srcsheet:1},'');
input.value='';filter();d.querySelector('.sh-body').scrollTop=0;
if(group){var g=d.querySelector('.sh-grp[data-g="'+group+'"]');if(g)g.scrollIntoView()}
else if(matchMedia('(hover:hover)').matches)input.focus()}
function close(){if(!d.open)return;if(history.state&&history.state.srcsheet)history.back();else d.close()}
addEventListener('popstate',function(){if(d.open)d.close();if(pending){var h=pending;pending=null;location.href=h}});
d.addEventListener('cancel',function(e){e.preventDefault();close()});
d.querySelector('.sh-x').addEventListener('click',close);
d.addEventListener('click',function(e){if(e.target===d){close();return}
var pin=e.target.closest('.pin');if(pin){var s=pin.closest('.sh-row').getAttribute('data-slug'),p=load('lite-pins'),i=p.indexOf(s);
if(i>=0)p.splice(i,1);else p.push(s);save('lite-pins',p);draw();filter();return}
var a=e.target.closest('a');if(a&&history.state&&history.state.srcsheet){e.preventDefault();pending=a.getAttribute('href');history.back()}});
input.addEventListener('keydown',function(e){if(e.key!=='Enter')return;var a=d.querySelector('.sh-grp .sh-row:not([hidden]) a');
if(a){e.preventDefault();a.click()}});
document.addEventListener('click',function(e){var b=e.target.closest('[data-sources]');if(!b)return;e.preventDefault();open(b.getAttribute('data-group'))});
addEventListener('pageshow',function(e){if(e.persisted){if(d.open)d.close();draw()}});
})()</script>"""


def page_html(site, title, content, back=False, right="", show_search=True, back_to=None, nav=True):
    """The shell around every page. `site` is the outlet (None for the landing page and hub-level pages);
    `back_to` is where Back leads when there's no history to return to (default: the outlet's front page);
    `nav` adds the sources sheet and its button (not on the PIN page)."""
    esc = html.escape
    accent = site.accent if site else HUB_ACCENT
    home = site.home if site else "/"
    back_link = f'<a class="back" href="{back_to or home}" onclick="{BACK_JS}">‹ Back</a>' if back else ""
    brand = f"{esc(site.brand)} <b>Lite</b>" if site else "News <b>Lite</b>"
    # On the hub's own pages, search across every outlet sits right next to the name.
    hub_search = ('<a class="icon hubsearch" href="/search" aria-label="Search all outlets">' + SEARCH_ICON + "</a>"
                  if not site and show_search else "")
    tools = right
    if site and site.search and show_search:
        tools += f'<a class="icon" href="{home}search" aria-label="Search {esc(site.name)}">{SEARCH_ICON}</a>'
    if nav:
        tools += f'<a class="icon" href="/" data-sources aria-label="All news sources">{OUTLETS_ICON}</a>'
    sheet = sources_sheet() + SOURCES_JS if nav else ""
    outlet_attr = f' data-outlet="{esc(site.slug)}"' if site and not site.hidden else ""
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
</head><body{outlet_attr}>
<div class="bar">{back_link}<a class="brand" href="{home}">{brand}</a>{hub_search}<span class="spacer"></span>{tools}</div>
<main>{content}</main>
{sheet}</body></html>"""


def anchor(name):
    return "s-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def story_row(st, note_date="%b %d"):
    esc = html.escape
    live = '<span class="live">LIVE</span>' if st["live"] else ""
    note = " · ".join(x for x in (st.get("kicker"), format_time(st.get("published"), note_date)) if x)
    note = f"<small>{esc(note)}</small>" if note else ""
    img = f'<img src="{esc(st["image"])}" alt="" loading="lazy">' if st["image"] else ""
    return f'<a class="story" href="{esc(st["link"])}"><span class="t">{live}{esc(st["title"])}{note}</span>{img}</a>'


def feed_switch(on):
    label = "Turn the news feed off" if on else "Turn the news feed on"
    return (f'<a class="switch{" on" if on else ""}" href="/feed?on={0 if on else 1}" role="switch" '
            f'aria-checked="{"true" if on else "false"}" aria-label="{label}">Feed<i></i></a>')


def render_landing(sites):
    esc = html.escape
    groups = {}
    for s in sites:
        groups.setdefault(s.group, []).append(s)
    parts = [f'<div class="hubhead"><h1 class="hub">Choose a news source</h1>{feed_switch(False)}</div>']
    for group, members in groups.items():
        parts.append(f'<h2 class="grp">{esc(group)}</h2><nav class="outlets">')
        parts.extend(f'<a class="outlet" href="{s.home}" style="--c:{s.accent}">'
                     f'<span class="o-name">{esc(s.name)}</span><span class="o-tag">{esc(s.tagline)}</span></a>'
                     for s in members)
        parts.append("</nav>")
    return page_html(None, "News Lite", "".join(parts))


# --------------------------------------------------------------------------- the news feed

# The feed on the landing page mixes every outlet's front page: each outlet's top stories first, then
# the newest dated stories, then everything else taken from the outlets in turns.
FEED_SUFFIX = "?from=feed"  # marks an article opened from the feed, so its Next button follows the feed
FEED_TOP_PER_OUTLET = 1
FEED_JUST_IN = 10
FEED_JUST_IN_PER_OUTLET = 3
FEED_JUST_IN_HOURS = 6
FEED_LIMIT = 150
FEED_SKIP_SECTIONS = re.compile(r"astrology|horoscope", re.I)
# Keeping the feed fast: it's rebuilt in the background every FEED_WARM_EVERY seconds while someone has
# opened it in the last FEED_WARM_WHILE_USED seconds, and a visit shows the last build at once (refreshing
# it behind the scenes) unless that is older than FEED_STALE_LIMIT. A build nobody has waited for yet
# waits at most FEED_WAIT seconds for the outlets; slower ones join the next build.
FEED_WARM_EVERY = 240
FEED_WARM_WHILE_USED = 12 * 3600
FEED_STALE_LIMIT = 15 * 60
FEED_WAIT = 4
FEED_FIRST = 30  # stories drawn with the page; the rest are added as the reader scrolls


def outlet_order(sections):
    """An outlet's stories in the order the feed uses them: the top three of its lead section, then its
    sections in turns, so one long section doesn't crowd out the rest."""
    lists = [list(stories) for name, stories in sections if not FEED_SKIP_SECTIONS.search(name)]
    if not lists:
        return []
    order, lists[0] = lists[0][:3], lists[0][3:]
    while any(lists):
        order.extend(lst.pop(0) for lst in lists if lst)
    return order


def build_feed(fronts):
    """fronts: [(site, front)] → [(heading, [(site, story)])]."""
    queues = [[(site, st) for st in outlet_order(front["sections"])] for site, front in fronts]
    random.shuffle(queues)  # outlets take turns in a fresh order each build, so no one outlet always leads
    seen_links, seen_titles = set(), set()

    def fresh(item):
        st = item[1]
        title = re.sub(r"\W+", " ", st["title"].lower()).strip()
        if st["link"] in seen_links or title in seen_titles:
            return False
        seen_links.add(st["link"])
        seen_titles.add(title)
        return True

    def take_turns(limit, per_outlet=None):
        taken, counts = [], [0] * len(queues)
        while len(taken) < limit and any(queues):
            for i, queue in enumerate(queues):
                while queue and (per_outlet is None or counts[i] < per_outlet):
                    item = queue.pop(0)
                    if fresh(item):
                        taken.append(item)
                        counts[i] += 1
                        break
            if per_outlet is not None and all(c >= per_outlet or not q for c, q in zip(counts, queues)):
                break
        return taken[:limit]

    top = take_turns(len(queues) * FEED_TOP_PER_OUTLET, FEED_TOP_PER_OUTLET)
    lead = next((i for i, item in enumerate(top) if item[1]["image"]), None)
    if lead:
        top.insert(0, top.pop(lead))  # the big first card needs a picture
    now = datetime.now(timezone.utc)
    dated = sorted((item for queue in queues for item in queue
                    if item[1]["published"] and (now - item[1]["published"]).total_seconds() < FEED_JUST_IN_HOURS * 3600),
                   key=lambda item: item[1]["published"], reverse=True)
    just_in, per_outlet = [], collections.Counter()
    for item in dated:
        if len(just_in) == FEED_JUST_IN:
            break
        if per_outlet[item[0].slug] < FEED_JUST_IN_PER_OUTLET and fresh(item):
            just_in.append(item)
            per_outlet[item[0].slug] += 1
    picks = take_turns(FEED_LIMIT - len(top) - len(just_in))
    return [(name, items) for name, items in
            (("Top stories", top), ("Just in", just_in), ("Picks for you", picks)) if items]


def ago(dt):
    if not dt:
        return ""
    seconds = (datetime.now(timezone.utc) - dt).total_seconds()
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return format_time(dt, "%b %d")


def feed_item(site, st, big=False, first=False, suffix=FEED_SUFFIX, full_time=False):
    """One story card with its outlet's badge. `full_time` shows the date and time ("Oct 5, 2026 · 6:47 AM")
    instead of "7h ago"; a story whose outlet gives no date but is on its front page now says so."""
    esc = html.escape
    live = '<span class="live">LIVE</span>' if st["live"] else ""
    source = (f'<span class="src" style="--c:{site.accent}"><i aria-hidden="true">{esc(site.brand[0])}</i>'
              f'{esc(site.name)}</span>')
    when = (format_time(st["published"]) or ("On the front page now" if st.get("front_now") else "")) if full_time         else ago(st["published"])
    note = " · ".join(x for x in (when, st.get("kicker")) if x)
    note = f"<small>{esc(note)}</small>" if note else ""
    href = esc(st["link"] + suffix)
    if big and st["image"]:
        summary = f'<span class="s">{esc(st["summary"])}</span>' if st["summary"] else ""
        return (f'<a class="fitem big" href="{href}"><img src="{esc(st.get("lead_image") or st["image"])}" alt="" '
                f'{"fetchpriority=high" if first else "loading=lazy"}><span class="fx">{source}<span class="t">{live}{esc(st["title"])}</span>'
                f'{summary}{note}</span></a>')
    img = f'<img src="{esc(st["image"])}" alt="" loading="lazy">' if st["image"] else ""
    return (f'<a class="fitem" href="{href}"><span class="fx">{source}<span class="t">{live}{esc(st["title"])}</span>'
            f'{note}</span>{img}</a>')


# Marks stories that weren't in the feed the last time it was opened on this device. The "new" set is
# kept for the tab's session so the badges survive going back and forth between the feed and articles.
FEED_NEW_JS = """<script>(function(){try{
var t=document.getElementById('feed-more'),items=[].slice.call(document.querySelectorAll('.fitem'));
if(t&&t.content)items=items.concat([].slice.call(t.content.querySelectorAll('.fitem')));
var links=items.map(function(a){return a.getAttribute('href')});
var seen=JSON.parse(localStorage.getItem('lite-feed-seen')||'[]'),known={};seen.forEach(function(l){known[l]=1});
var fresh=seen.length?links.filter(function(l){return !known[l]}):[];
if(fresh.length)sessionStorage.setItem('lite-feed-new',JSON.stringify(fresh));
else fresh=JSON.parse(sessionStorage.getItem('lite-feed-new')||'[]');
var isNew={};fresh.forEach(function(l){isNew[l]=1});
items.forEach(function(a){if(isNew[a.getAttribute('href')])a.classList.add('new')});
localStorage.setItem('lite-feed-seen',JSON.stringify(seen.filter(function(l){return links.indexOf(l)<0})
.concat(links).slice(-1500)))}catch(e){}})()</script>"""


# Stories past the first FEED_FIRST wait in a <template> (not drawn, images not fetched) until the reader
# scrolls near the end, or until returning to the list needs them to find the last-read story.
FEED_MORE_JS = """<script>(function(){var t=document.getElementById('feed-more');if(!t)return;
function more(){if(t.parentNode)t.parentNode.replaceChild(t.content,t)}window.feedMore=more;
if(!('IntersectionObserver' in window))return more();
new IntersectionObserver(function(e,o){if(e[0].isIntersecting){o.disconnect();more()}},{rootMargin:'1500px'})
.observe(document.getElementById('feed-end'))})()</script>"""


def render_feed(sites, feed, failed, fetched):
    esc = html.escape
    # Quick row: "All sources" (the sheet), then pinned and recent outlets (filled in on the device), then
    # the groups, each opening the sheet at that group.
    groups = list(dict.fromkeys(s.group for s in sites))
    quick = (f'<button class="all" type="button" data-sources>{OUTLETS_ICON}All {len(sites)} sources</button>'
             '<span id="quick-mine" style="display:contents"></span>'
             + "".join(f'<button class="grp-btn" type="button" data-sources data-group="{esc(g)}">{esc(g)}</button>'
                       for g in groups))
    parts = [f'<div class="hubhead"><h1 class="hub">For you</h1>{feed_switch(True)}</div>',
             f'<nav class="quick" aria-label="News sources">{quick}</nav><div class="feed">']
    shown = 0
    for heading, items in feed:
        for i, (site, st) in enumerate(items):
            if shown == FEED_FIRST:
                parts.append('<div id="feed-end"></div><template id="feed-more">')
            if i == 0:
                parts.append(f'<h2 class="sec">{esc(heading)}</h2>')
            parts.append(feed_item(site, st, big=i % 8 == 0, first=shown == 0))
            shown += 1
    parts.append("</template></div>" if shown > FEED_FIRST else "</div>")
    if failed:
        parts.append(f'<p class="fnote">Couldn’t load {esc(", ".join(s.name for s in failed))} right now.</p>')
    if not feed:
        parts.append('<p class="err">The feed couldn’t be loaded. Pull to refresh.</p>')
    parts.append(FEED_MORE_JS + HOME_JS + FEED_NEW_JS)
    updated = datetime.fromtimestamp(fetched).strftime("%I:%M %p").lstrip("0")
    return page_html(None, "News Lite", "".join(parts), right=f'<span class="updated">Updated {updated}</span>')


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


def render_article(site, a, up_next=None, list_page=None):
    """`up_next` is (section name, story) for the story after this one in the list it was opened from:
    the outlet's front page or, when `list_page` is "/", the news feed."""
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
    body, lead_caption = without_repeated_lead(a["body"], a.get("image"))
    if a.get("image"):
        caption_text = a.get("caption") or lead_caption
        caption = f'<figcaption>{esc(caption_text)}</figcaption>' if caption_text else ""
        parts.append(f'<figure class="hero"><img src="{esc(safe_url(a["image"]))}" alt="">{caption}</figure>')
    parts.append(f'<div class="body">{body}</div>')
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
    parts.append(LAST_READ_JS.format(home=list_page or site.home))
    return page_html(site, a["title"], "".join(parts), back=True, right=next_button, back_to=list_page)


# --------------------------------------------------------------------------- search across every outlet

# Search covers the latest stories of every outlet (their front pages, kept fresh in the background) plus,
# for outlets with a search of their own (TOI, the WordPress blogs), up to SEARCH_PER_OUTLET of its
# results. Outlets slower than SEARCH_WAIT seconds are left out of that search.
SEARCH_WAIT = 4
SEARCH_PER_OUTLET = 8
SEARCH_LIMIT = 80


def search_words(text):
    """The words of a query or headline, lowercased; single letters are too common to search for."""
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 1]


def match_score(st, words):
    """How well a story matches: every word must start a word of its headline, summary or section;
    headline matches count three times. 0 means no match."""
    title = search_words(st["title"])
    rest = search_words(st.get("summary", "") + " " + st.get("kicker", ""))
    score = 0
    for word in words:
        if any(t.startswith(word) for t in title):
            score += 3
        elif any(t.startswith(word) for t in rest):
            score += 1
        else:
            return 0
    return score


def rank_results(found):
    """found: {link: (score, when, site, story)} → [(site, story)], newest first (better match breaks ties).
    `when` is the story's time; undated stories from a front page count as current, since they're on it now."""
    ordered = sorted(found.values(), key=lambda item: (-item[1], -item[0]))
    return [(site, st) for _, _, site, st in ordered][:SEARCH_LIMIT]


def render_global_search(sites, query, results=None):
    esc = html.escape
    autofocus = "" if query else " autofocus"
    parts = [f'<form class="search" action="/search" method="get" role="search">'
             f'<input type="search" name="q" value="{esc(query)}" placeholder="Search all outlets"'
             f' aria-label="Search all outlets" enterkeyhint="search" autocomplete="off"{autofocus}>'
             f'<button type="submit">Search</button></form>']
    if results is None:
        parts.append(f'<p class="fnote">Searches the latest stories from all {len(sites)} outlets, plus the full '
                     f'archives of {", ".join(s.name for s in sites if s.search)}.</p>')
    else:
        items = results["items"]
        parts.append(f'<p class="fnote">{len(items)} {"story" if len(items) == 1 else "stories"} for “{esc(query)}”'
                     + (f' · couldn’t search {esc(", ".join(s.name for s in results["slow"]))}' if results["slow"] else "")
                     + "</p>")
        if not items:
            parts.append('<p class="err">Nothing found. Try fewer or different words.</p>')
        parts.extend(feed_item(site, st, suffix="", full_time=True) for site, st in items)
    return page_html(None, f"{query} · Search" if query else "Search", "".join(parts), back=True, show_search=False)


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
        f'<button type="submit">Unlock</button></form>'), nav=False)


# --------------------------------------------------------------------------- PIN lock

# The PIN and cookie-signing key live here, kept out of git: {"pin": "...", "cookie_key": "<generated>"}
SETTINGS_FILE = os.path.join(ROOT, "settings.local.json")
AUTH_COOKIE = "lite_auth"
FEED_COOKIE = "lite_feed"       # "1" when the landing page shows the news feed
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


def iso(dt):
    return dt.isoformat() if dt else None


def outlet_json(site):
    return {"slug": site.slug, "name": site.name, "brand": site.brand, "tagline": site.tagline, "accent": site.accent,
            "group": site.group, "search": bool(site.search), "origin": site.origin}


def story_json(st, site):
    return {"title": st["title"], "link": st["link"], "image": st.get("image") or "",
            "lead_image": st.get("lead_image") or st.get("image") or "", "summary": st.get("summary") or "",
            "published": iso(st.get("published")), "live": bool(st.get("live")), "kicker": st.get("kicker") or "",
            "outlet": site.slug if site else "", "front_now": bool(st.get("front_now"))}


def make_handler(sites):
    """One handler for the whole hub: "/" lists the outlets, "/<slug>/..." belongs to that outlet."""
    by_slug = {site.slug: site for site in sites}
    every_site = sites
    sites = [site for site in sites if not site.hidden]  # listed outlets: landing page, feed, search, API
    OUTLETS[:] = sites
    caches = {site.slug: Cache() for site in every_site}
    hub_cache = Cache()

    def next_site(link):
        return by_slug.get(link.lstrip("/").split("/", 1)[0])

    def resolve_link(target):
        """Where /go/<url> sends the reader: the reader page of the outlet that can show that article; the
        article itself when it's on an outlet's site but isn't a page the reader shows; else None."""
        target = urllib.parse.unquote(target) if target.startswith(("http%3A", "https%3A")) else target
        target = re.sub(r"^(https?):/+", r"\1://", target.strip())  # proxies may squash "//" in a path
        parts = urllib.parse.urlsplit(target)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        # Tracking parameters (Yahoo's ?.tsrc=rss, utm_*) mean nothing to the reader.
        query = urllib.parse.urlencode([(k, v) for k, v in urllib.parse.parse_qsl(parts.query)
                                        if not (k.startswith("utm_") or k in (".tsrc", "tsrc", "ncid", "guccounter"))])
        clean = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
        for site in sites:
            if site.read_path(clean):
                return site.local_link(clean)
        host = parts.hostname.lower().removeprefix("www.")
        if any(urllib.parse.urlsplit(site.origin).hostname.lower().removeprefix("www.") == host for site in sites):
            return clean  # a page on an outlet's site that its reader doesn't show (a quote page, a hub): the original
        general = by_slug.get("web")
        return general.local_link(clean) if general and general.read_path(clean) else clean

    def outlet_link(url):
        """The reader link for an article a listed outlet handles, else None (for links inside general articles)."""
        for site in sites:
            if site.read_path(url):
                return site.local_link(url)
        return None

    for site in every_site:
        if site.hidden:
            site.outlet_link = staticmethod(outlet_link)
    pool = ThreadPoolExecutor(max_workers=len(sites) + 4, thread_name_prefix="feed")
    refreshing = threading.Lock()
    last_feed_visit = [0.0]

    def log(message, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%d/%b/%Y %H:%M:%S"), message % args))

    def front_data(site):
        return caches[site.slug].get("front", FRONT_TTL, lambda: {"front": site.front(), "fetched": time.time()})

    def load_front(site):
        try:
            return front_data(site)["front"]
        except Exception as exc:
            log("feed: %s front failed: %r", site.slug, exc)
            return None

    def build_feed_now(max_wait=None):
        """Build the feed from every outlet's front page (loaded in parallel) and cache it. With `max_wait`,
        outlets still loading after that many seconds are left out; they keep loading for the next build."""
        futures = [pool.submit(load_front, site) for site in sites]
        done, pending = wait(futures, timeout=max_wait)
        fronts = [(site, future.result()) for site, future in zip(sites, futures) if future in done]
        ok = [(site, front) for site, front in fronts if front]
        if not ok:
            raise RuntimeError("no outlet loaded")
        data = build_feed(ok), [site for site, front in fronts if not front], time.time()
        # A partial feed is stored as already due for a refresh, so the next visit fills in the gaps.
        hub_cache.put("feed", data, time.time() - FRONT_TTL if pending else None)
        return data

    def refresh_in_background():
        if not refreshing.acquire(blocking=False):
            return  # a refresh is already running

        def run():
            try:
                build_feed_now()
            except Exception as exc:
                log("feed refresh failed: %r", exc)
            finally:
                refreshing.release()
        threading.Thread(target=run, daemon=True).start()

    def current_feed():
        last_feed_visit[0] = time.time()
        hit = hub_cache.peek("feed")
        age = time.time() - hit[0] if hit else None
        if hit and age < FEED_STALE_LIMIT:
            if age >= FRONT_TTL:
                refresh_in_background()
            return hit[1]
        return build_feed_now(max_wait=FEED_WAIT)

    def search_all(query):
        """{"items": [(site, story)], "slow": [outlets whose own search didn't answer in time]}."""
        words = search_words(query)
        fronts = {site: pool.submit(load_front, site) for site in sites}
        searches = {site: pool.submit(site.search, query, 1) for site in sites if site.search}
        done, _ = wait(list(fronts.values()) + list(searches.values()), timeout=SEARCH_WAIT)
        found = {}

        def add(site, st, score, undated=0):
            when = st["published"].timestamp() if st.get("published") else undated
            if score and (st["link"] not in found or found[st["link"]][0] < score):
                found[st["link"]] = (score, when, site, st)

        for site, future in fronts.items():
            front = future.result() if future in done else None
            for _, stories in (front or {}).get("sections") or []:
                for st in stories:
                    add(site, st if st.get("published") else dict(st, front_now=True), match_score(st, words),
                        undated=time.time())
        slow = []
        for site, future in searches.items():
            try:
                results = future.result() if future in done else None
            except Exception as exc:
                log("search: %s failed: %r", site.slug, exc)
                results = None
            if results is None:
                slow.append(site)
                continue
            for rank, st in enumerate(results["stories"][:SEARCH_PER_OUTLET]):
                # The outlet's search also looks inside articles, so a result whose headline and summary don't
                # have the words still counts, as the weakest match.
                add(site, st, max(match_score(st, words), 1) - rank * 0.01)
        return {"items": rank_results(found), "slow": slow}

    def keep_feed_warm():
        """Runs for the life of the server: builds the feed once at start, then keeps it fresh while in use."""
        first = True
        while True:
            if first or time.time() - last_feed_visit[0] < FEED_WARM_WHILE_USED:
                try:
                    build_feed_now()
                except Exception as exc:
                    log("feed warm-up failed: %r", exc)
            first = False
            time.sleep(FEED_WARM_EVERY)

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
            path = urllib.parse.urlsplit(self.path).path
            api = path == "/api/unlock"  # the Android app's unlock: same PIN and cookie, JSON answers
            if path != "/unlock" and not api:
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
                message = "Too many wrong PINs. Try again in 15 minutes."
                if api:
                    return self.send_json({"error": message}, 429)
                return self.send_html(render_pin(next_path, message), 429)
            entered = form.get("pin", [""])[0].strip()
            if PIN and hmac.compare_digest(entered.encode(), PIN.encode()):
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                cookie = (f"{AUTH_COOKIE}={AUTH_TOKEN}; Max-Age={AUTH_COOKIE_DAYS * 86400}; "
                          f"Path=/; HttpOnly; SameSite=Lax{secure}")
                if api:
                    return self.send_json({"ok": True}, extra_headers={"Set-Cookie": cookie})
                return self.send_body(b"", "text/plain", 303, extra_headers={"Location": next_path, "Set-Cookie": cookie})
            record_pin_failure(client)
            self.log_error("wrong PIN from %s", client)
            if api:
                return self.send_json({"error": "Wrong PIN. Try again."}, 401)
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
            if path.startswith("/api/"):
                if not self.is_unlocked():
                    return self.send_json({"error": "pin"}, 401)
                return self.api(path, urllib.parse.parse_qs(url.query))
            if not self.is_unlocked():
                return self.send_html(render_pin(safe_next(self.path)), 401)
            if path == "/":
                # Not stored for long: the page changes when the feed switch is flipped.
                if not self.feed_on():
                    return self.send_html(render_landing(sites))
                return self.respond(None, lambda: render_feed(sites, *current_feed()), 0,
                                    "Couldn't load the news feed. Pull to refresh.")
            if path == "/search":
                return self.global_search(urllib.parse.parse_qs(url.query))
            if path.startswith("/go/") or path == "/go":
                # /go/<article URL> (or /go?url=...): open any article in the reader that handles its site.
                target = self.path[len("/go/"):] if path.startswith("/go/") else \
                    urllib.parse.parse_qs(url.query).get("url", [""])[0]
                link = resolve_link(target)
                return self.redirect(link) if link else self.send_html(
                    render_error(None, "That isn't a web address News Lite can open."), 400)
            if path == "/feed":
                on = urllib.parse.parse_qs(url.query).get("on", ["1"])[0] == "1"
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                return self.send_body(b"", "text/plain", 303, extra_headers={
                    "Location": "/",
                    "Set-Cookie": f"{FEED_COOKIE}={int(on)}; Max-Age={AUTH_COOKIE_DAYS * 86400}; "
                                  f"Path=/; SameSite=Lax{secure}"})
            if path == "/unlock":
                return self.redirect("/")

            slug, _, rest = path.lstrip("/").partition("/")
            site = by_slug.get(slug)
            if site is None:
                return self.send_html(render_error(None, "Page not found."), 404)
            if site.hidden and not rest.startswith("read/"):
                return self.redirect("/")
            if path == f"/{slug}":
                return self.redirect(site.home)
            cache = caches[slug]
            rest = "/" + rest
            if rest == "/":
                return self.respond(site, lambda: self.front_page(site, cache), 60,
                                    "Couldn't load the front page. Pull to refresh.")
            if rest.startswith("/read/"):
                source_path = rest[len("/read"):]
                original = site.original(source_path)
                if not site.read_path(original):
                    return self.send_html(render_error(site, "That link isn't supported.", original), 404)
                live = bool(LIVE_PATH.search(source_path))
                from_feed = url.query == FEED_SUFFIX[1:]
                return self.respond(
                    site, lambda: render_article(site, cache.get("a:" + source_path, LIVE_TTL if live else ARTICLE_TTL,
                                                                 lambda: site.article(source_path)),
                                                 (self.feed_next if from_feed else self.up_next)(site, cache, source_path),
                                                 "/" if from_feed else None),
                    30 if live else 600, "Couldn't load this article.", original)
            if rest == "/search" and site.search:
                return self.search_page(site, cache, urllib.parse.parse_qs(url.query))
            self.send_html(render_error(site, "Page not found."), 404)

        # ------------------------------------------------------------------- JSON API (the Android app)

        def api(self, path, params):
            """JSON versions of the pages, for the app. Stories link to "/<outlet>/read/<path>" like the site;
            the app asks /api/article?link=<that> for one."""
            def arg(name, default=""):
                return params.get(name, [default])[0]
            try:
                if path == "/api/outlets":
                    return self.send_json({"outlets": [outlet_json(s) for s in sites]}, max_age=3600)
                if path == "/api/feed":
                    feed, failed, fetched = current_feed()
                    return self.send_json({
                        "sections": [{"name": name, "stories": [story_json(st, site) for site, st in items]}
                                     for name, items in feed],
                        "failed": [s.slug for s in failed], "fetched": fetched})
                if path.startswith("/api/front/"):
                    site = by_slug.get(path[len("/api/front/"):].strip("/"))
                    if site is None:
                        return self.send_json({"error": "No such outlet."}, 404)
                    data = front_data(site)
                    return self.send_json({"outlet": site.slug, "fetched": data["fetched"], "sections": [
                        {"name": name, "stories": [story_json(st, site) for st in stories]}
                        for name, stories in data["front"]["sections"]]}, max_age=60)
                if path == "/api/article":
                    return self.api_article(arg("link"), arg("from") == "feed")
                if path == "/api/search":
                    return self.api_search(" ".join(arg("q").replace("/", " ").split())[:80], arg("outlet"),
                                           arg("page", "1"))
                return self.send_json({"error": "Not found."}, 404)
            except UpstreamBusy:
                return self.send_json({"error": "Too many requests right now. Try again in a minute."}, 429)
            except Exception as exc:
                self.log_error("%s failed: %r", self.path, exc)
                return self.send_json({"error": "The source site isn't answering. Try again in a moment."}, 502)

        def api_search(self, query, outlet_slug, page):
            outlet = by_slug.get(outlet_slug)
            if outlet is not None:
                if not outlet.search:
                    return self.send_json({"error": "This outlet has no search."}, 404)
                try:
                    page = min(max(int(page), 1), 50)
                except ValueError:
                    page = 1
                if not query:
                    return self.send_json({"stories": [], "more": False})
                found = caches[outlet.slug].get(f"s:{page}:{query.lower()}", FRONT_TTL,
                                                lambda: outlet.search(query, page))
                return self.send_json({"stories": [story_json(st, outlet) for st in found["stories"]],
                                       "more": found["more"]})
            if not search_words(query):
                return self.send_json({"stories": [], "slow": []})
            found = hub_cache.get("search:" + " ".join(search_words(query)), FRONT_TTL, lambda: search_all(query))
            return self.send_json({"stories": [story_json(st, site) for site, st in found["items"]],
                                   "slow": [s.slug for s in found["slow"]]})

        def api_article(self, link, from_feed):
            slug, _, rest = (link or "").split("?")[0].lstrip("/").partition("/")
            site = by_slug.get(slug)
            if site is None or not rest.startswith("read/"):
                return self.send_json({"error": "That link isn't supported."}, 404)
            source_path = rest[len("read"):]
            original = site.original(source_path)
            if not site.read_path(original):
                return self.send_json({"error": "That link isn't supported.", "original": original}, 404)
            cache = caches[slug]
            live = bool(LIVE_PATH.search(source_path))
            try:
                a = cache.get("a:" + source_path, LIVE_TTL if live else ARTICLE_TTL, lambda: site.article(source_path))
            except NotAvailable as exc:
                return self.send_json({"error": str(exc), "original": original}, 404)
            except NotAnArticle:
                return self.send_json({"error": f"This link goes to a {site.name} topic or product page, which the "
                                                "reader doesn't show.", "original": original}, 404)
            except urllib.error.HTTPError as exc:
                if exc.code in (404, 410):
                    return self.send_json({"error": "This story isn't available anymore.", "original": original}, 404)
                raise
            body, lead_caption = without_repeated_lead(a["body"], a.get("image"))
            up_next = (self.feed_next if from_feed else self.up_next)(site, cache, source_path)
            nxt = None
            if up_next:
                label, story_next = up_next
                link_next = story_next["link"].removesuffix(FEED_SUFFIX)
                nxt = {"label": label, "story": story_json(dict(story_next, link=link_next), next_site(link_next))}
            return self.send_json({
                "outlet": site.slug, "link": f"/{slug}/read{source_path}", "title": a["title"],
                "dek": a.get("dek") or "", "byline": a.get("byline") or "", "published": iso(a.get("published")),
                "image": safe_url(a.get("image")), "caption": a.get("caption") or lead_caption, "body": body,
                "source": a["source"], "kicker": a.get("kicker") or "",
                "related": [{"heading": heading, "stories": [story_json(st, site) for st in stories]}
                            for heading, stories in a.get("related") or []],
                "next": nxt}, max_age=30 if live else 600)

        def send_json(self, data, status=200, max_age=0, extra_headers=None):
            self.send_body(json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8",
                           status, max_age, extra_headers)

        def front_data(self, site, cache):
            return front_data(site)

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

        def feed_on(self):
            cookies = http.cookies.SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except http.cookies.CookieError:
                return False
            morsel = cookies.get(FEED_COOKIE)
            return morsel is not None and morsel.value == "1"

        def feed_next(self, site, cache, source_path):
            """(outlet name, story) after this article in the news feed as last shown."""
            try:
                hit = hub_cache.peek("feed")  # the feed the reader saw, however old
                feed = (hit[1] if hit else current_feed())[0]
            except Exception:
                return None
            here = site.local_link(site.origin + source_path)
            order = [item for _, items in feed for item in items]
            for i, (_, st) in enumerate(order):
                if st["link"] == here and i + 1 < len(order):
                    nxt_site, nxt = order[i + 1]
                    return nxt_site.name, dict(nxt, link=nxt["link"] + FEED_SUFFIX)
            return None

        def global_search(self, params):
            query = " ".join(params.get("q", [""])[0].replace("/", " ").split())[:80]
            if not search_words(query):
                return self.send_html(render_global_search(sites, query))
            self.respond(None, lambda: render_global_search(sites, query, hub_cache.get(
                "search:" + " ".join(search_words(query)), FRONT_TTL, lambda: search_all(query))),
                300, "Search isn't working right now. Try again in a moment.")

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
            except NotAvailable as exc:
                return self.send_html(render_error(site, str(exc), original), 404)
            except NotAnArticle as exc:
                self.log_error("%s: not an article (%s)", self.path, exc)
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

    Handler.keep_feed_warm = staticmethod(keep_feed_warm)
    return Handler


def serve(sites, host, port):
    """Run the hub (landing page plus every outlet under /<slug>/) until interrupted."""
    if sys.stderr is None:  # pythonw with nowhere to write
        sys.stderr = open(os.devnull, "w")
    handler = make_handler(sites)
    server = ThreadingHTTPServer((host, port), handler)
    threading.Thread(target=handler.keep_feed_warm, daemon=True, name="feed-warmer").start()
    server.daemon_threads = True
    print(f"News Lite on http://{host}:{port}/ with {', '.join('/' + s.slug + '/' for s in sites)} "
          f"(PIN lock {'on' if PIN else 'OFF'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
