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
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bs4 import BeautifulSoup, Comment

from lite import fresh as fresh_mod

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
    timeout = 20  # seconds; a site with a slow server can raise its own fetcher's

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
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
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
        if re.fullmatch(r"[*•·~_–—\s-]{3,}", el.get_text()) and not el.find("img"):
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
    extra = False       # True for the outlets behind the "More outlets" switch (lite/sites/__init__.py MORE)
    hidden = False      # True for readers that aren't outlets (the general reader): not listed, no feed or search
    opens_on_site = False  # True when the reader can't show its stories: a story link goes to the outlet's page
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
.menubtn{border:0;background:none;cursor:pointer;margin:0 -6px 0 -8px}
.foot{display:flex;flex-wrap:wrap;justify-content:center;gap:6px 20px;max-width:720px;margin:0 auto;padding:22px 16px 40px;
  border-top:1px solid var(--line);color:var(--muted);font-size:14px}
.foot a{color:var(--accent);font-weight:600;padding:6px 0}
.foot span{width:100%;text-align:center;font-size:12.5px}
.totop{position:fixed;right:16px;bottom:calc(18px + env(safe-area-inset-bottom));z-index:30;width:46px;height:46px;
  border:1px solid var(--line);border-radius:50%;background:var(--bg);color:var(--fg);font-size:22px;cursor:pointer;
  box-shadow:0 2px 10px rgba(0,0,0,.2)}
.totop[hidden]{display:none}
body.menu-open .totop{display:none}
.drawer-bg{position:fixed;inset:0;z-index:40;background:rgba(0,0,0,.45);opacity:0;pointer-events:none;transition:opacity .2s}
.drawer{position:fixed;top:0;bottom:0;left:0;z-index:41;display:flex;flex-direction:column;width:min(340px,86vw);
  background:var(--bg);color:var(--fg);box-shadow:4px 0 24px rgba(0,0,0,.25);transform:translateX(-102%);visibility:hidden;
  transition:transform .22s ease,visibility 0s linear .22s}
body.menu-open .drawer{transform:none;visibility:visible;transition:transform .22s ease}
body.menu-open .drawer-bg{opacity:1;pointer-events:auto}
body.menu-open{overflow:hidden}
.dhead{display:flex;align-items:center;gap:10px;flex:none;height:52px;padding:0 6px 0 16px;border-bottom:1px solid var(--line)}
.dclose{border:0;background:none;color:var(--fg);font-size:21px;cursor:pointer;width:44px;height:44px}
.dbody{flex:1;overflow-y:auto;overscroll-behavior:contain;padding:4px 0 32px;font-size:15px;line-height:1.35}
.dload,.dnote{margin:0;padding:14px 16px;color:var(--muted);font-size:13px}
.dnote{padding-top:4px}
.dsearch{display:flex;align-items:center;gap:8px;height:42px;margin:12px 16px 8px;padding:0 14px;border-radius:21px;
  background:var(--card);color:var(--muted)}
.dsearch svg{flex:none;width:18px;height:18px}
.dsearch input{flex:1;min-width:0;height:100%;border:0;background:none;color:var(--fg);font:inherit;font-size:16px;outline:none}
.dsec{padding:4px 0 8px;border-bottom:1px solid var(--line)}
.dsec:last-child{border-bottom:0}
.dsec h3{margin:12px 16px 6px;color:var(--muted);font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.6px}
.dlink{display:flex;align-items:center;gap:12px;padding:10px 16px;font-size:16px;font-weight:600}
.dlink .e{width:24px;text-align:center;font-size:18px}
.dlink small{margin-left:auto;color:var(--muted);font-weight:400;font-size:13px}
.dlink:hover,.dout a:hover,.dnew:hover{background:var(--card)}
.dwx,.dmk{display:flex;flex-wrap:wrap;gap:4px 14px;padding:3px 16px;color:var(--muted);font-size:14px}
.dwx b,.dmk b{color:var(--fg);font-weight:600}
.dmk .up{color:#188038}.dmk .dn{color:#c5221f}
@media (prefers-color-scheme:dark){.dmk .up{color:#81c995}.dmk .dn{color:#f28b82}}
.dtrend{display:flex;flex-wrap:wrap;gap:6px;padding:2px 16px 6px}
.dtrend a{padding:6px 12px;border:1px solid var(--line);border-radius:999px;font-size:13.5px;font-weight:600}
.dgrp summary{display:flex;align-items:center;gap:8px;padding:8px 16px 4px;cursor:pointer;list-style:none;font-size:14px;
  font-weight:700}
.dgrp summary::-webkit-details-marker{display:none}
.dgrp summary small{color:var(--muted);font-weight:400}
.dgrp summary .dglink{color:inherit;text-decoration:underline;text-decoration-color:var(--line);text-underline-offset:3px}
.dgrp summary::after{content:"▾";margin-left:auto;color:var(--muted)}
.dgrp:not([open]) summary::after{content:"▸"}
.dout{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 4px;padding:0 8px 6px}
.dout a{display:flex;align-items:center;gap:8px;min-width:0;padding:7px 8px;border-radius:8px;font-size:14.5px}
.dout a span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dout a i,.dnew i{flex:none;display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--c)}
.dout a.here{background:var(--card);font-weight:700}
.dnew{display:block;padding:8px 16px;font-weight:600}
.dnew small{display:flex;align-items:center;gap:6px;margin-bottom:2px;color:var(--muted);font-size:12.5px;font-weight:400}
.dswitches{display:flex;gap:20px;padding:2px 16px}
h1.hub{font-size:22px;margin:22px 0 14px}
.grp{margin:22px 0 10px;color:var(--muted);font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:.6px}
.hubhead+.grp{margin-top:6px}
.outlets{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}
.outlet{display:flex;flex-direction:column;gap:3px;padding:13px 14px;border-radius:12px;background:var(--card);
  border-left:5px solid var(--c)}
.outlet .o-name{font-size:17px;font-weight:700;line-height:1.25}
.newb{display:inline-block;margin-left:6px;padding:0 5px;border-radius:4px;background:var(--accent);color:#fff;
  font:700 10px/17px -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;letter-spacing:.4px;vertical-align:3px}
.outlet .o-tag{color:var(--muted);font-size:13px;line-height:1.35}
@media (prefers-color-scheme:dark){.outlet{border-left-color:color-mix(in srgb,var(--c) 60%,#fff)}}
.hubhead{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;column-gap:12px}
.switches{display:flex;gap:16px;margin-left:auto}
.switch{display:flex;align-items:center;gap:8px;flex:none;padding:8px 0;color:var(--muted);font-size:14px;font-weight:600}
.switch i{position:relative;width:42px;height:26px;border-radius:13px;background:var(--line);transition:background .15s}
.switch i::after{content:"";position:absolute;top:3px;left:3px;width:20px;height:20px;border-radius:50%;
  background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.35);transition:left .15s}
.switch.on{color:var(--fg)}
.switch.on i{background:var(--accent)}
.switch.on i::after{left:19px}
@media (prefers-color-scheme:dark){.switch i{background:#444}.switch.on i{background:var(--accent)}}
.freshbar{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;margin:4px 0 10px;color:var(--muted);font-size:13px}
.fresh{position:relative;flex:none}
.fresh summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:6px;padding:6px 12px;border-radius:999px;
  border:1px solid var(--line);color:var(--fg);font-size:14px;font-weight:600;white-space:nowrap}
.fresh summary::-webkit-details-marker{display:none}
.fresh summary::after{content:"▾";color:var(--muted);font-size:12px}
.fresh.on summary{background:var(--accent);border-color:var(--accent);color:#fff}
.fresh.on summary::after{color:#fff}
.fresh .fmenu{position:absolute;z-index:20;top:calc(100% + 6px);left:0;min-width:170px;display:flex;flex-direction:column;
  padding:6px;border-radius:12px;background:var(--bg);border:1px solid var(--line);box-shadow:0 8px 24px rgba(0,0,0,.18)}
.fresh .fmenu a{padding:9px 12px;border-radius:8px;font-size:15px;color:var(--fg)}
.fresh .fmenu a.cur{color:var(--accent);font-weight:700}
.fresh .fmenu a:hover{background:var(--card)}
.freshbar .fx-all{color:var(--accent);font-weight:600}
.srcs{display:flex;flex-wrap:wrap;gap:8px;padding:0 0 6px}
.srcs a{display:flex;align-items:center;gap:6px;flex:none;padding:7px 13px 7px 11px;border-radius:999px;
  background:var(--card);font-size:13px;font-weight:600}
.srcs a::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--c)}
.feed .grp{margin:26px 0 0}
.today{display:flex;flex-wrap:wrap;align-items:center;gap:4px 14px;margin:-6px 0 14px;color:var(--muted);font-size:14px}
.today b{color:var(--fg);font-weight:600}
.today .up{color:#188038}.today .dn{color:#c5221f}
@media (prefers-color-scheme:dark){.today .up{color:#81c995}.today .dn{color:#f28b82}}
.today a{color:inherit}
.today .newnote{color:var(--accent);font-weight:600}
.trend h2.grp{margin:14px 0 8px}
.tchips{display:flex;flex-wrap:wrap;gap:6px}
.tchips a{display:flex;align-items:center;gap:6px;padding:7px 13px;border-radius:999px;font-size:14px;font-weight:600;
  border:1px solid var(--line);background:var(--bg)}
.tchips a small{color:var(--muted);font-weight:500;font-size:12px}
.tchips a.hot{border-color:color-mix(in srgb,var(--accent) 40%,var(--line))}
.tchips a.hot::before{content:"↗";color:var(--accent);font-weight:700}
.tnote{color:var(--muted);font-size:12px;margin:8px 0 18px}
.web{margin-top:22px}
.web a{display:block;padding:11px 0;border-bottom:1px solid var(--line)}
.web a b{display:block;font-size:16px;line-height:1.35}
.web a small{color:var(--muted);font-size:13px}
.cover{margin-top:26px}
.stand{padding:0 0 16px;border-bottom:1px solid var(--line)}
.stand-h{display:flex;align-items:center;gap:9px;padding:14px 0 9px;font-size:17px;font-weight:700}
.stand-h i{flex:none;width:24px;height:24px;border-radius:6px;background:var(--c);color:#fff;font:700 13px/24px
  -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-style:normal;text-align:center}
.stand-h em{margin:-8px 0 -8px auto;padding:8px 0 8px 14px;font-style:normal;font-size:14.5px;font-weight:600;
  color:var(--accent);white-space:nowrap}
.stand-wrap{position:relative}
.sarr{display:none;position:absolute;top:calc(min(72vw,300px) * 9 / 32 - 22px);z-index:2;width:40px;height:44px;
  border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--fg);font-size:24px;line-height:1;
  cursor:pointer;box-shadow:0 1px 6px rgba(0,0,0,.18)}
.sarr.prev{left:-10px}.sarr.next{right:-10px}
@media (hover:hover){.stand-wrap.more-r .sarr.next,.stand-wrap.more-l .sarr.prev{display:block}}
.stand-row{display:flex;gap:12px;overflow-x:auto;margin:0 -16px;padding:0 16px 2px;scroll-padding:0 16px;
  scroll-snap-type:x mandatory;scrollbar-width:none;-webkit-overflow-scrolling:touch}
.stand-row::-webkit-scrollbar{display:none}
.sc{flex:0 0 min(72%,300px);min-width:0;scroll-snap-align:start}
.sc img,.sc .ph{display:block;width:100%;aspect-ratio:16/9;object-fit:cover;border-radius:10px;background:var(--card)}
.sc .ph{display:flex;flex-direction:column;justify-content:center;gap:10px;padding:14px 16px}
.sc .ph i{flex:none;width:30px;height:30px;border-radius:8px;background:var(--c);color:#fff;font:700 15px/30px
  -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-style:normal;text-align:center}
.sc .ph span{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;color:var(--muted);
  font-size:14px;line-height:1.4}
.sc .t{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;margin-top:8px;
  font-size:16px;font-weight:600;line-height:1.33}
.sc small{display:block;margin-top:3px;color:var(--muted);font-size:13px}
a.sc:visited .t{color:var(--muted)}
.sc.new .t::before{content:"NEW";display:inline-block;margin-right:6px;padding:0 6px;border-radius:3px;
  background:var(--accent);color:#fff;font-size:10px;font-weight:700;letter-spacing:.4px;vertical-align:2px;line-height:17px}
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
a.fitem:visited .t{color:var(--muted)}
.fnote{color:var(--muted);font-size:13px;text-align:center;margin-top:18px}
@media (max-width:360px){.fitem>img{width:84px;height:84px}.fitem .t{font-size:17px}}
.search{position:sticky;top:52px;z-index:4;display:flex;gap:8px;margin:4px -16px 6px;padding:12px 16px 10px;
  background:var(--bg)}
.search input{flex:1;min-width:0;font:inherit;font-size:17px;padding:10px 12px;border:1px solid var(--line);
  border-radius:8px;background:var(--card);color:var(--fg);-webkit-appearance:none;appearance:none}
.search input:focus{outline:2px solid var(--accent);outline-offset:-1px}
.search button{font:inherit;font-size:16px;font-weight:600;padding:0 16px;border:0;border-radius:8px;
  background:var(--accent);color:#fff}
.more{display:block;margin:18px 0 0;padding:13px;text-align:center;border-radius:8px;background:var(--card);
  font-weight:600;font-size:15px}
main{max-width:720px;margin:0 auto;padding:0 16px 48px;overflow-wrap:break-word}
.chips{position:sticky;top:52px;z-index:4;display:flex;gap:8px;overflow-x:auto;padding:10px 16px;margin:0 -16px;
  scrollbar-width:none;background:var(--bg);border-bottom:1px solid var(--line)}
.chips::-webkit-scrollbar{display:none}
.chips a{flex:none;padding:7px 13px;border-radius:999px;background:var(--card);font-size:14px;font-weight:600}
.chips~h2.sec{scroll-margin-top:118px}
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
/* deal cards (the Verge's product grids): two across on a phone, like the original */
.deals{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:26px 14px;margin:1.4em 0}
.deals.one{grid-template-columns:minmax(0,260px)}
.deal{display:flex;flex-direction:column;min-width:0}
.body .deal img,.deal .dnoimg{display:block;width:100%;aspect-ratio:1;object-fit:cover;border-radius:6px;margin:0;
 background:var(--card)}
.body .deal h3{font-size:16.5px;line-height:1.3;margin:10px 0 4px}
.body .deal p{margin:0}
.deal .dp{font-size:15.5px;margin-bottom:6px!important}
.deal .dp s{color:var(--muted);font-size:14px}
.deal .dp .off{color:var(--accent);font-size:14px;font-weight:700}
.deal .dd{display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden;font-size:15px;line-height:1.45}
.deal .dt{display:none}
.deal .dt:checked+.dd{display:block}
.deal .dm{align-self:flex-start;margin-top:2px;color:var(--accent);font-size:14px;text-decoration:underline;cursor:pointer}
.deal .dm::before{content:"Read more"}
.deal .dt:checked~.dm::before{content:"Show less"}
.deal .shops{display:flex;flex-direction:column;gap:7px;margin-top:auto;padding-top:12px}
.body .deal .shops a{display:block;padding:9px 6px;border:1.5px solid var(--accent);border-radius:6px;color:var(--accent);
 font-size:13px;font-weight:700;line-height:1.25;text-align:center;text-decoration:none;overflow-wrap:anywhere}
.update{border-left:2px solid var(--accent);padding:0 0 2px 14px;margin:0 0 24px}
.update .when{color:var(--accent);font-size:13px;font-weight:700}
.body .update h3{font-size:18px;margin:.15em 0 .45em}
.nextbtn{color:var(--accent);font-weight:700;font-size:16px;padding:8px 2px;margin-right:8px;white-space:nowrap;flex:none}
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
var r=a.getBoundingClientRect();if(r.top<60||r.bottom>innerHeight||r.left<0||r.right>innerWidth)
a.scrollIntoView({block:'center',inline:'start'})}catch(e){}}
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
HOME_ICON = ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
             'stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 11 12 4l8.5 7"/>'
             '<path d="M6 9.5V20h4.5v-5.5h3V20H18V9.5"/></svg>')
MENU_ICON = ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
             'stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h16"/></svg>')
HUB_ACCENT = "#2f3b52"

# Chrome can install News Lite as an app (⋮ › Add to Home screen › Install). It opens in a window of its own, and
# a story that opens on its outlet's site (WSJ) shows over it with an ✕ that returns to News Lite. Chrome fetches
# the manifest and icons without cookies, so they're served without the PIN.
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
MANIFEST = {
    "id": "/", "name": "News Lite", "short_name": "News Lite", "description": "Ad-free news from many outlets",
    "start_url": "/", "scope": "/", "display": "standalone", "background_color": "#ffffff", "theme_color": "#ffffff",
    "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
              {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
              {"src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
    # Long-press the app icon for these.
    "shortcuts": [{"name": "Search all outlets", "short_name": "Search", "url": "/search",
                   "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"}]},
                  {"name": "Surprise me: a random story", "short_name": "Surprise me", "url": "/random",
                   "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"}]}],
    # Once installed, News Lite is in the phone's Share menu: sharing a link from Chrome (or any app) opens
    # /share?title=...&text=...&url=..., which sends it to /go/<link>.
    "share_target": {"action": "/share", "method": "GET",
                     "params": {"title": "title", "text": "text", "url": "url"}},
}
APP_FILES = {"/manifest.webmanifest": (json.dumps(MANIFEST).encode(), "application/manifest+json")}
for _name in ("icon-192.png", "icon-512.png", "icon-maskable-512.png"):
    with open(os.path.join(STATIC_DIR, _name), "rb") as _f:
        APP_FILES["/" + _name] = (_f.read(), "image/png")
# Every page but the PIN page ends with a footer, and a "back to top" button appears after a couple of screens.
FOOTER = ('<footer class="foot"><a href="#" onclick="scrollTo({top:0,behavior:\'smooth\'});return false">↑ Back to top</a>'
          '<a href="/">Home</a><a href="/search">Search</a><span>News Lite · ad-free reader</span></footer>'
          '<button type="button" class="totop" aria-label="Back to top" hidden>↑</button>'
          "<script>(function(){var b=document.querySelector('.totop');if(!b)return;function f(){b.hidden=scrollY<innerHeight*2}"
          "addEventListener('scroll',f,{passive:true});f();b.onclick=function(){scrollTo({top:0,behavior:'smooth'})}})()</script>")
# The ☰ menu (pages without a Back button): an empty drawer filled from /menu when it's first opened (lite/menu.py).
# Opening it adds a history entry, so the phone's Back button closes it; a link chosen in it first takes that entry
# back off, so Back from the page it opens returns here.
DRAWER = ('<div class="drawer-bg"></div><nav class="drawer" id="drawer" aria-label="Menu"><div class="dhead">'
          '<a class="brand" href="/">News <b>Lite</b></a><span class="spacer"></span>'
          '<button type="button" class="dclose" aria-label="Close menu">✕</button></div>'
          '<div class="dbody"><form class="dsearch" action="/search" method="get" role="search">' + SEARCH_ICON +
          '<input type="search" name="q" placeholder="Search all outlets" aria-label="Search all outlets" '
          'enterkeyhint="search" autocomplete="off"></form><div class="dsec">'
          '<a class="dlink" href="/"><span class="e">🏠</span>Home</a>'
          '<a class="dlink" href="/search"><span class="e">🔥</span>Trending &amp; search</a>'
          '<a class="dlink" href="/random"><span class="e">🎲</span>Surprise me<small>a random story</small></a>'
          '<a class="dlink" href="https://finance.vtjiggy.duckdns.org/"><span class="e">📈</span>Classic Finance'
          '<small>↗</small></a></div><div class="dlive"><p class="dload">Loading news sites…</p></div></div></nav>')
MENU_JS = """<script>(function(){var btn=document.querySelector('.menubtn'),d=document.getElementById('drawer');if(!btn||!d)return;
var body=d.querySelector('.dlive'),loading=null,pending=null,cls=document.body.classList;
function load(){if(loading)return loading;loading=fetch('/menu',{credentials:'same-origin'}).then(function(r){
 if(!r.ok)throw r.status;return r.text()}).then(function(h){body.innerHTML=h;var p=location.pathname;
 body.querySelectorAll('a[data-home]').forEach(function(a){if(p.indexOf(a.getAttribute('href'))===0)a.classList.add('here')})
 }).catch(function(){loading=null;body.innerHTML='<p class="dload">Couldn\u2019t load the menu. <a href="/">Home</a></p>'});return loading}
function shut(){cls.remove('menu-open');btn.setAttribute('aria-expanded','false')}
function open(){if(cls.contains('menu-open'))return;load();cls.add('menu-open');btn.setAttribute('aria-expanded','true');
 history.pushState({drawer:1},'');setTimeout(function(){d.querySelector('.dclose').focus({preventScroll:true})},60)}
function close(){if(!cls.contains('menu-open'))return;if(history.state&&history.state.drawer)history.back();else shut()}
btn.addEventListener('pointerdown',load);btn.addEventListener('click',open);
d.querySelector('.dclose').addEventListener('click',close);document.querySelector('.drawer-bg').addEventListener('click',close);
addEventListener('keydown',function(e){if(e.key==='Escape')close()});
addEventListener('popstate',function(){shut();if(pending){var h=pending;pending=null;location.href=h}});
function leave(url,e){if(history.state&&history.state.drawer){e.preventDefault();pending=url;history.back()}}
d.addEventListener('click',function(e){var a=e.target.closest('a[href]');if(a)leave(a.href,e)});
d.addEventListener('submit',function(e){var f=e.target;leave(f.action+'?'+new URLSearchParams(new FormData(f)),e)});
addEventListener('pageshow',function(e){if(e.persisted)shut()});})()</script>"""

def page_html(site, title, content, back=False, right="", show_search=True, back_to=None, layout="", menu=True):
    """The shell around every page. `site` is the outlet (None for the landing page and hub-level pages);
    `back_to` is where Back leads when there's no history to return to (default: the outlet's front page);
    `layout` is a class for <body> ("msn" also puts a search box in the bar on wide screens); `menu` adds the
    ☰ menu (on pages without a Back button)."""
    esc = html.escape
    accent = site.accent if site else HUB_ACCENT
    home = site.home if site else "/"
    back_link = f'<a class="back" href="{back_to or home}" onclick="{BACK_JS}">‹ Back</a>' if back else ""
    with_menu = menu and not back
    menu_button = ('<button type="button" class="icon menubtn" aria-label="Menu" aria-controls="drawer" '
                   f'aria-expanded="false">{MENU_ICON}</button>' if with_menu else "")
    brand = f"{esc(site.brand)} <b>Lite</b>" if site else "News <b>Lite</b>"
    # On the hub's own pages, search across every outlet sits right next to the name.
    hub_search = ('<a class="icon hubsearch" href="/search" aria-label="Search all outlets">' + SEARCH_ICON + "</a>"
                  if not site and show_search else "")
    if layout == "msn" and hub_search:
        hub_search = ('<form class="msearch" action="/search" method="get" role="search">' + SEARCH_ICON +
                      '<input type="search" name="q" placeholder="Search all outlets" aria-label="Search all outlets"'
                      ' enterkeyhint="search" autocomplete="off"></form>'
                      + hub_search.replace('class="icon hubsearch"', 'class="icon hubsearch msearch-icon"'))
    tools = right
    if site and site.search and show_search:
        tools += f'<a class="icon" href="{home}search" aria-label="Search {esc(site.name)}">{SEARCH_ICON}</a>'
    elif site and show_search:
        tools += f'<a class="icon" href="/search" aria-label="Search all outlets">{SEARCH_ICON}</a>'
    if site:
        tools += f'<a class="icon" href="/" aria-label="Home: all news outlets">{HOME_ICON}</a>'
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="referrer" content="same-origin">
<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#111111" media="(prefers-color-scheme: dark)">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/icon-192.png">
<title>{esc(title)}</title>
<style>:root{{--accent:{accent};--accent-dark:color-mix(in srgb,{accent} 55%,#fff)}}{CSS}</style>
<script>addEventListener('error',function(e){{if(e.target.tagName==='IMG')e.target.style.display='none'}},true)</script>
</head><body{f' class="{layout}"' if layout else ""}>
<div class="bar">{back_link}{menu_button}<a class="brand" href="{home}">{brand}</a>{hub_search}<span class="spacer"></span>{tools}</div>
<main>{content}</main>
{FOOTER if menu else ""}{DRAWER + MENU_JS if with_menu else ""}</body></html>"""


def anchor(name):
    return "s-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def story_row(st, note_date="%b %d", relative=False):
    """`relative` shows "2h ago" (or "~2h ago" from when an undated story was first seen) instead of the date."""
    esc = html.escape
    live = '<span class="live">LIVE</span>' if st["live"] else ""
    when = when_text(st) if relative else format_time(st.get("published"), note_date)
    note = " · ".join(x for x in (st.get("kicker"), when) if x)
    note = f"<small>{esc(note)}</small>" if note else ""
    img = f'<img src="{esc(st["image"])}" alt="" loading="lazy">' if st["image"] else ""
    return f'<a class="story" href="{esc(st["link"])}"><span class="t">{live}{esc(st["title"])}{note}</span>{img}</a>'


def feed_switch(on):
    label = "Turn the news feed off" if on else "Turn the news feed on"
    return (f'<a class="switch{" on" if on else ""}" href="/feed?on={0 if on else 1}" role="switch" '
            f'aria-checked="{"true" if on else "false"}" aria-label="{label}">Feed<i></i></a>')


def msn_switch(on):
    label = "Turn the MSN layout off" if on else "Turn the MSN layout on"
    return (f'<a class="switch{" on" if on else ""}" href="/msn?on={0 if on else 1}" role="switch" '
            f'aria-checked="{"true" if on else "false"}" aria-label="{label}">MSN<i></i></a>')


def more_switch(on):
    label = "Stop listing the new outlets" if on else "List the new outlets"
    return (f'<a class="switch{" on" if on else ""}" href="/more?on={0 if on else 1}" role="switch" '
            f'aria-checked="{"true" if on else "false"}" aria-label="{label}">More outlets<i></i></a>')


def switches(feed_on):
    return f'<span class="switches">{msn_switch(False)}{feed_switch(feed_on)}</span>'


NEW_BADGE = '<em class="newb">NEW</em>'  # marks the outlets behind the "More outlets" switch


def render_landing(sites):
    esc = html.escape
    groups = {}
    for s in sites:
        groups.setdefault(s.group, []).append(s)
    parts = [f'<div class="hubhead"><h1 class="hub">Choose a news source</h1>{switches(False)}</div>']
    for group, members in groups.items():
        parts.append(f'<h2 class="grp">{esc(group)}</h2><nav class="outlets">')
        parts.extend(f'<a class="outlet" href="{s.home}" style="--c:{s.accent}">'
                     f'<span class="o-name">{esc(s.name)}{NEW_BADGE if s.extra else ""}</span>'
                     f'<span class="o-tag">{esc(s.tagline)}</span></a>'
                     for s in members)
        parts.append("</nav>")
    return page_html(None, "News Lite", "".join(parts))


# --------------------------------------------------------------------------- the news feed

# With the feed switch on, the home page is a newsstand: under a chip for every outlet, each outlet's latest
# stories in a row that scrolls sideways, the outlets grouped as on the landing page.
FEED_SUFFIX = "?from=feed"  # marks an article opened from the home page, so its Next button follows the rows
STAND_PER_OUTLET = 8
STAND_FIRST = 6  # outlets drawn with the page; the rest are added as the reader scrolls
FEED_SKIP_SECTIONS = re.compile(r"astrology|horoscope", re.I)
# Keeping it fast: it's rebuilt in the background every FEED_WARM_EVERY seconds while someone has opened it
# in the last FEED_WARM_WHILE_USED seconds, and a visit shows the last build at once (refreshing it behind
# the scenes) unless that is older than FEED_STALE_LIMIT. A build nobody has waited for yet waits at most
# FEED_WAIT seconds for the outlets; slower ones join the next build.
FEED_WARM_EVERY = 240
FEED_WARM_WHILE_USED = 12 * 3600
FEED_STALE_LIMIT = 15 * 60
FEED_WAIT = 4
FEED_IDLE_EVERY = 15 * 60  # how often the front pages are still read when nobody has opened the feed lately


def dedupe_front(front):
    """The front page with each story once: a later copy of a link (ignoring a trailing "/") is dropped."""
    seen, sections = set(), []
    for name, stories in front.get("sections") or []:
        kept = []
        for st in stories:
            key = st["link"].rstrip("/")
            if key not in seen:
                seen.add(key)
                kept.append(st)
        if kept:
            sections.append((name, kept))
    return dict(front, sections=sections)


def outlet_order(sections):
    """An outlet's stories in the order its row uses them: the top three of its lead section, then its
    sections in turns, so one long section doesn't crowd out the rest."""
    lists = [list(stories) for name, stories in sections if not FEED_SKIP_SECTIONS.search(name)]
    if not lists:
        return []
    order, lists[0] = lists[0][:3], lists[0][3:]
    while any(lists):
        order.extend(lst.pop(0) for lst in lists if lst)
    return order


def build_newsstand(fronts, cutoff=None):
    """fronts: [(site, front)] in landing-page order → [(site, [story])], up to STAND_PER_OUTLET each. With
    `cutoff` (a Unix time), only stories published (or first seen) since then."""
    stands = []
    for site, front in fronts:
        seen, stories = set(), []
        for st in outlet_order(front["sections"]):
            if cutoff and not fresh_mod.is_fresh(st, cutoff):
                continue
            if st["link"] not in seen:
                seen.add(st["link"])
                stories.append(st)
        if stories:
            stands.append((site, stories[:STAND_PER_OUTLET]))
    return stands


def ago(dt):
    if not dt:
        return ""
    seconds = (datetime.now(timezone.utc) - dt).total_seconds()
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return format_time(dt, "%b %d")


def when_text(st):
    """ "7h ago" from the published time; "~7h ago" from when an undated story was first seen."""
    when, estimated = fresh_mod.story_time(st)
    text = ago(when)
    return "~" + text if text and estimated else text


def fresh_picker(minutes, back):
    """The "Any time ▾" picker: a drop-down of links to /fresh, which remembers the choice and comes back."""
    esc = html.escape
    links = "".join(
        f'<a href="/fresh?{esc(urllib.parse.urlencode({"m": m, "back": back}))}"'
        f'{" class=cur" if m == minutes else ""}>{esc(label)}</a>' for m, label in fresh_mod.CHOICES)
    label = fresh_mod.LABELS[minutes]
    return (f'<details class="fresh{" on" if minutes else ""}"><summary aria-label="Show stories from: {label}">'
            f'🕒 {esc(label)}</summary><nav class="fmenu">{links}</nav></details>')


def fresh_bar(minutes, back, hidden=0, undated_note=True):
    """The picker with, when it's on, how many stories it's hiding and a link back to all of them."""
    note = ""
    if minutes:
        all_link = f'<a class="fx-all" href="/fresh?{html.escape(urllib.parse.urlencode({"m": 0, "back": back}))}">Show all</a>'
        hidden_text = f"{hidden} older or undated hidden · " if hidden else ""
        note = f"<span>{hidden_text}{all_link}</span>"
    return f'<div class="freshbar">{fresh_picker(minutes, back)}{note}</div>'


def feed_item(site, st, big=False, first=False, suffix=FEED_SUFFIX, full_time=False):
    """One story card with its outlet's badge. `full_time` shows the date and time ("Oct 5, 2026 · 6:47 AM")
    instead of "7h ago"; a story whose outlet gives no date but is on its front page now says so."""
    esc = html.escape
    live = '<span class="live">LIVE</span>' if st["live"] else ""
    source = (f'<span class="src" style="--c:{site.accent}"><i aria-hidden="true">{esc(site.brand[0])}</i>'
              f'{esc(site.name)}</span>')
    when = (format_time(st["published"]) or ("On the front page now" if st.get("front_now") else "")) if full_time         else when_text(st)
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
var t=document.getElementById('feed-more'),items=[].slice.call(document.querySelectorAll('.sc'));
if(t&&t.content)items=items.concat([].slice.call(t.content.querySelectorAll('.sc')));
var links=items.map(function(a){return a.getAttribute('href')});
var seen=JSON.parse(localStorage.getItem('lite-feed-seen')||'[]'),known={};seen.forEach(function(l){known[l]=1});
var fresh=seen.length?links.filter(function(l){return !known[l]}):[];
if(fresh.length)sessionStorage.setItem('lite-feed-new',JSON.stringify(fresh));
else fresh=JSON.parse(sessionStorage.getItem('lite-feed-new')||'[]');
var isNew={};fresh.forEach(function(l){isNew[l]=1});
var n=0;items.forEach(function(a){if(isNew[a.getAttribute('href')]){a.classList.add('new');n++}});
var note=document.querySelector('.today');if(n&&note){var x=document.createElement('span');x.className='newnote';
x.textContent=n+' NEW since your last visit';note.appendChild(x)}
localStorage.setItem('lite-feed-seen',JSON.stringify(seen.filter(function(l){return links.indexOf(l)<0})
.concat(links).slice(-1500)))}catch(e){}})()</script>"""


# The rows' arrows (shown with a mouse or trackpad, when there's more to that side) move a row about a screen.
ROW_ARROWS_JS = """<script>(function(){
function mark(w){var r=w.querySelector('.stand-row');if(!r)return;w.classList.toggle('more-l',r.scrollLeft>8);
 w.classList.toggle('more-r',r.scrollLeft+r.clientWidth<r.scrollWidth-8)}
function all(){document.querySelectorAll('.stand-wrap').forEach(mark)}
all();addEventListener('load',all);addEventListener('resize',all);
new MutationObserver(all).observe(document.querySelector('.feed')||document.body,{childList:true});
document.addEventListener('scroll',function(e){var t=e.target;if(t.classList&&t.classList.contains('stand-row'))mark(t.parentNode)},true);
document.addEventListener('click',function(e){var b=e.target.closest('.sarr');if(!b)return;var r=b.parentNode.querySelector('.stand-row');
 r.scrollBy({left:(b.classList.contains('next')?1:-1)*Math.max(200,r.clientWidth*0.85),behavior:'smooth'})});
})()</script>"""

# Outlets past the first STAND_FIRST wait in a <template> (not drawn, images not fetched) until the reader
# scrolls near the end, or until returning to the list needs them to find the last-read story.
FEED_MORE_JS = """<script>(function(){var t=document.getElementById('feed-more');if(!t)return;
function more(){if(t.parentNode)t.parentNode.replaceChild(t.content,t)}window.feedMore=more;
if(!('IntersectionObserver' in window))return more();
new IntersectionObserver(function(e,o){if(e[0].isIntersecting){o.disconnect();more()}},{rootMargin:'1500px'})
.observe(document.getElementById('feed-end'))})()</script>"""


def stand_card(site, st, first=False):
    """One story in an outlet's row: its picture (or, without one, a plain panel with the outlet's badge and the
    story's summary), the headline and how long ago it was published."""
    esc = html.escape
    image = (st.get("lead_image") if first else "") or st["image"]
    if image:
        picture = f'<img src="{esc(image)}" alt="" {"fetchpriority=high" if first else "loading=lazy"}>'
    else:
        summary = f'<span>{esc(st["summary"])}</span>' if st["summary"] else ""
        picture = (f'<span class="ph" style="--c:{site.accent}"><i aria-hidden="true">{esc(site.brand[0])}</i>'
                   f'{summary}</span>')
    live = '<span class="live">LIVE</span>' if st["live"] else ""
    return (f'<a class="sc" href="{esc(st["link"] + FEED_SUFFIX)}">{picture}<span class="t">{live}{esc(st["title"])}</span>'
            f'<small>{esc(when_text(st))}</small></a>')


def today_line(extras):
    """ "Thursday, Oct 22 · ☀️ 48° Seattle, 56/41 · S&P 500 −1.21% · …"."""
    esc = html.escape
    parts = [f'<b>{datetime.now().strftime("%A, %b %d").replace(" 0", " ")}</b>']
    weather = (extras or {}).get("weather")
    if weather:
        hi_lo = f", {round(weather['high'])}/{round(weather['low'])}" if weather.get("high") is not None else ""
        rain = f" · {weather['rain']}% rain" if (weather.get("rain") or 0) >= 30 else ""
        parts.append(f'<span title="{esc(weather["words"])}">{weather["icon"]} {weather["temp"]}° Seattle{hi_lo}{rain}</span>')
    for m in (extras or {}).get("markets") or []:
        cls = "up" if m["pct"] >= 0 else "dn"
        parts.append(f'<a href="https://finance.vtjiggy.duckdns.org/">{esc(m["name"])} '
                     f'<span class="{cls}">{"+" if m["pct"] >= 0 else "−"}{abs(m["pct"]):.2f}%</span></a>')
    return f'<div class="today">{"".join(parts)}</div>'


def trend_href(query):
    return "/search?" + urllib.parse.urlencode({"q": query})


def trending_block(extras):
    """Trending searches (Google Trends), each a search on News Lite."""
    esc = html.escape
    searches = (extras or {}).get("searches") or []
    if not searches:
        return ""
    parts = ['<section class="trend"><h2 class="grp">Trending searches</h2><div class="tchips">']
    for t in searches:
        count = f'<small>{t["count"]}</small>' if t["count"] else ""
        parts.append(f'<a class="{"hot" if t["traffic"] >= 10000 else ""}" href="{esc(trend_href(t["query"]))}">'
                     f'{esc(t["term"])}{count}</a>')
    parts.append("</div>")
    parts.append('<p class="tnote">Trending searches come from Google Trends (Washington, then the US); numbers are '
                 'News Lite stories. Tap one to search every outlet.</p></section>')
    return "".join(parts)


def render_feed(sites, stands, failed, fetched, extras=None, minutes=0):
    """The home page with the feed switch on: the Today line, trending, a chip for every outlet, then the
    newsstand (only stories from the last `minutes` when the picker is on)."""
    esc = html.escape
    chips = "".join(f'<a href="{s.home}" style="--c:{s.accent}">{esc(s.brand)}</a>' for s in sites)
    parts = [f'<div class="hubhead"><h1 class="hub">For you</h1>{switches(True)}</div>', today_line(extras),
             fresh_bar(minutes, "/"), trending_block(extras),
             f'<h2 class="grp">{len(sites)} outlets</h2><nav class="srcs" aria-label="News sources">{chips}</nav><div class="feed">']
    group = None
    for n, (site, stories) in enumerate(stands):
        if n == STAND_FIRST:
            parts.append('<div id="feed-end"></div><template id="feed-more">')
        if site.group != group:
            group = site.group
            parts.append(f'<h2 class="grp">{esc(group)}</h2>')
        parts.append(f'<section class="stand"><a class="stand-h" href="{site.home}" style="--c:{site.accent}">'
                     f'<i aria-hidden="true">{esc(site.brand[0])}</i><span>{esc(site.name)}</span><em>See all ›</em></a>'
                     f'<div class="stand-wrap"><div class="stand-row">'
                     + "".join(stand_card(site, st, first=n == 0 and i == 0) for i, st in enumerate(stories))
                     + '</div><button type="button" class="sarr prev" aria-label="Earlier stories">‹</button>'
                       '<button type="button" class="sarr next" aria-label="More stories">›</button></div></section>')
    parts.append("</template></div>" if len(stands) > STAND_FIRST else "</div>")
    if failed:
        parts.append(f'<p class="fnote">Couldn’t load {esc(", ".join(s.name for s in failed))} right now.</p>')
    if not stands:
        parts.append(f'<p class="err">Nothing from the last {fresh_mod.SHORT[minutes]}.</p>' if minutes else
                     '<p class="err">The news couldn’t be loaded. Pull to refresh.</p>')
    parts.append(FEED_MORE_JS + HOME_JS + FEED_NEW_JS + ROW_ARROWS_JS)
    updated = datetime.fromtimestamp(fetched).strftime("%I:%M %p").lstrip("0")
    return page_html(None, "News Lite", "".join(parts), right=f'<span class="updated">Updated {updated}</span>')


def render_front(site, front, fetched, minutes=0):
    esc = html.escape
    full = front
    front, hidden = fresh_mod.filter_front(front, fresh_mod.cutoff_for(minutes))
    sections = front["sections"]
    parts = [fresh_bar(minutes, site.home, hidden)]
    if not sections and minutes:
        undated = not any(st.get("published") for _, stories in full["sections"] for st in stories)
        why = (f" {esc(site.name)} doesn’t date its stories, so News Lite times them from when they first appear on its"
               " front page; new ones will show here." if undated else "")
        parts.append(f'<p class="err">Nothing from {esc(site.name)} in the last {fresh_mod.SHORT[minutes]}.{why}</p>')
    if len(sections) > 1:
        parts.append('<nav class="chips">' + "".join(f'<a href="#{anchor(n)}">{esc(n)}</a>' for n, _ in sections)
                     + "</nav>")
    for s_index, (name, stories) in enumerate(sections):
        parts.append(f'<h2 class="sec" id="{anchor(name)}">{esc(name)}</h2>')
        for i, st in enumerate(stories):
            if s_index == 0 and i == 0:
                live = '<span class="live">LIVE</span>' if st["live"] else ""
                img = (f'<img src="{esc(st.get("lead_image") or st["image"])}" alt="" fetchpriority="high">'
                       if st["image"] else "")
                summary = f'<span class="s">{esc(st["summary"])}</span>' if st["summary"] else ""
                parts.append(f'<a class="lead" href="{esc(st["link"])}">{img}'
                             f'<span class="t">{live}{esc(st["title"])}</span>{summary}</a>')
            else:
                parts.append(story_row(st, relative=bool(minutes)))
    parts.append(HOME_JS)
    updated = datetime.fromtimestamp(fetched).strftime("%I:%M %p").lstrip("0")
    return page_html(site, f"{site.brand} Lite", "".join(parts), right=f'<span class="updated">Updated {updated}</span>')


def render_article(site, a, up_next=None, list_page=None, coverage=()):
    """`up_next` is (section name, story) for the story after this one in the list it was opened from:
    the outlet's front page or, when `list_page` is "/", the news feed. `coverage` is [(site, story)]: the same
    story at other outlets."""
    esc = html.escape
    words = len(re.sub(r"<[^>]+>", " ", a["body"]).split())
    minutes = f"{max(1, round(words / 230))} min read" if words >= 150 else ""
    meta = " · ".join(x for x in (a.get("byline"), format_time(a.get("published")), minutes) if x)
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
    if coverage:
        parts.append('<h2 class="sec cover">Also covering this story</h2>')
        parts.extend(feed_item(other, st, suffix="") for other, st in coverage)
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


def render_global_search(sites, query, results=None, extras=None):
    """`extras` adds trending searches under an empty search, and Google's news links for a trending term
    ("Around the web", opened in the reader through /go/)."""
    esc = html.escape
    autofocus = "" if query else " autofocus"
    parts = [f'<form class="search" action="/search" method="get" role="search">'
             f'<input type="search" name="q" value="{esc(query)}" placeholder="Search all outlets"'
             f' aria-label="Search all outlets" enterkeyhint="search" autocomplete="off"{autofocus}>'
             f'<button type="submit">Search</button></form>']
    if results is None:
        parts.append(f'<p class="fnote">Searches the latest stories from all {len(sites)} outlets, plus the full '
                     f'archives of {sum(1 for s in sites if s.search)} of them.</p>')
        parts.append(trending_block(extras))
    else:
        items = results["items"]
        parts.append(f'<p class="fnote">{len(items)} {"story" if len(items) == 1 else "stories"} for “{esc(query)}”'
                     + (f' · {esc(" and ".join(s.name for s in results["slow"]))}: '
                        f'{"its own search" if len(results["slow"]) == 1 else "their own searches"} didn’t answer in time, '
                        f'so only {"its" if len(results["slow"]) == 1 else "their"} latest stories are included'
                        if results["slow"] else "")
                     + "</p>")
        if not items:
            parts.append('<p class="err">Nothing found. Try fewer or different words.</p>')
        parts.extend(feed_item(site, st, suffix="", full_time=True) for site, st in items)
        key = " ".join(search_words(query))
        trend = next((t for t in (extras or {}).get("searches") or [] if " ".join(search_words(t["query"])) == key), None)
        if trend and trend["news"]:
            parts.append('<h2 class="sec web">Around the web</h2><div class="web">')
            parts.extend(f'<a href="/go/{esc(n["url"])}"><b>{esc(n["title"])}</b><small>{esc(n["source"])}</small></a>'
                         for n in trend["news"])
            parts.append('</div><p class="fnote">From Google Trends; opens in News Lite’s reader when it can.</p>')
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


def readable(site, link):
    """Whether Next should go to this story: not one that opens on the outlet's own site (WSJ) and not one
    already found to be for subscribers only."""
    return not site.opens_on_site and link not in (getattr(site, "paid", None) or ())


def render_error(site, message, original=None, up_next=None):
    """An error page; for an article that can't be shown, `up_next` (section, story) keeps the Next chain going."""
    link = (f'<p><a class="orig" href="{html.escape(original)}" target="_blank" rel="noopener noreferrer">'
            f'Try the original page ↗</a></p>') if original else ""
    if up_next:
        section, nxt = up_next
        link += (f'<a class="upnext" href="{html.escape(nxt["link"])}" onclick="{NEXT_JS}">'
                 f'<span class="t"><small>Up next · {html.escape(section)}</small>{html.escape(nxt["title"])}</span>'
                 f'<span class="arrow" aria-hidden="true">›</span></a>')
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
        f'<button type="submit">Unlock</button></form>'), menu=False)


# --------------------------------------------------------------------------- PIN lock

# The PIN and cookie-signing key live here, kept out of git: {"pin": "...", "cookie_key": "<generated>"}
SETTINGS_FILE = os.path.join(ROOT, "settings.local.json")
AUTH_COOKIE = "lite_auth"
FEED_COOKIE = "lite_feed"       # "1" when the landing page shows the news feed
# "1"/"0": the home page uses / doesn't use the MSN-style layout (wins over the feed switch). It's on unless a
# device turns it off. Renamed from lite_msn on 2026-11-27, when MSN became the default, so every device starts on it.
MSN_COOKIE = "lite_layout_msn"
MORE_COOKIE = "lite_more"       # "1"/"0": this device lists / doesn't list the outlets added 2026-11-19 (sites.MORE)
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
# The "More outlets" feature flag: whether devices that haven't flipped the switch list the outlets added on
# 2026-11-19. Off until they're enabled for everyone ("more_outlets_default": true in settings.local.json).
MORE_OUTLETS_DEFAULT = bool(_settings.get("more_outlets_default", False))
# Whether devices that haven't flipped the MSN switch get the MSN layout (the default since 2026-11-27).
MSN_DEFAULT = bool(_settings.get("msn_default", True))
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


SHARED_LINK = re.compile(r"https?://[^\s<>\"']+", re.I)
SHARED_SAFE = ":/?#[]@!$&'()*+,;=%~"  # a shared link's own punctuation stays; spaces and non-ASCII are escaped


def shared_link(params):
    """The web address in what the Share menu sent: its url field, else the first link in its text or title
    (Chrome on Android usually puts the page's address in text, after the page title)."""
    for key in ("url", "text", "title"):
        for value in params.get(key, []):
            match = SHARED_LINK.search(value)
            if match:
                return match.group(0).rstrip(".,;:!?)]}»”’")
    return None


def safe_next(target):
    """Where to go after unlocking: only a path on this site (no open redirect, no header injection)."""
    return target if re.fullmatch(r"/(?![/\\])[^\x00-\x1f\x7f]*", target or "") else "/"


# --------------------------------------------------------------------------- server

LIVE_PATH = re.compile(r"/live(?:blog)?/|/live-")


def make_handler(sites):
    """One handler for the whole hub: "/" lists the outlets, "/<slug>/..." belongs to that outlet."""
    by_slug = {site.slug: site for site in sites}
    every_site = sites
    sites = [site for site in sites if not site.hidden]  # listed outlets: landing page, feed, search
    # With the "More outlets" switch off, only the original outlets are listed (the new ones still load in the
    # background, so turning the switch on is instant and their first-seen times stay current). `usual_sites` are
    # those listed on a device that hasn't flipped the switch.
    base_sites = [site for site in sites if not site.extra]
    usual_sites = sites if MORE_OUTLETS_DEFAULT else base_sites
    caches = {site.slug: Cache() for site in every_site}
    hub_cache = Cache()

    def next_site(link):
        return by_slug.get(link.lstrip("/").split("/", 1)[0])

    def resolve_link(target, listed):
        """Where /go/<url> sends the reader: the reader page of the outlet (of those `listed`) that can show that
        article; the article itself when it's on an outlet's site but isn't a page the reader shows; else None."""
        target = urllib.parse.unquote(target) if target.startswith(("http%3A", "https%3A")) else target
        target = re.sub(r"^(https?):/+", r"\1://", target.strip())  # proxies may squash "//" in a path
        parts = urllib.parse.urlsplit(target)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        # Tracking parameters (Yahoo's ?.tsrc=rss, utm_*) mean nothing to the reader.
        query = urllib.parse.urlencode([(k, v) for k, v in urllib.parse.parse_qsl(parts.query)
                                        if not (k.startswith("utm_") or k in (".tsrc", "tsrc", "ncid", "guccounter"))])
        clean = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))
        for site in listed:
            if site.read_path(clean):
                return site.local_link(clean)
        host = parts.hostname.lower().removeprefix("www.")
        if any(urllib.parse.urlsplit(site.origin).hostname.lower().removeprefix("www.") == host for site in listed):
            return clean  # a page on an outlet's site that its reader doesn't show (a quote page, a hub): the original
        general = by_slug.get("web")
        return general.local_link(clean) if general and general.read_path(clean) else clean

    def outlet_link(url):
        """The reader link for an article a listed outlet handles, else None (for links inside general articles)."""
        for site in usual_sites:
            if site.read_path(url):
                return site.local_link(url)
        return None

    for site in every_site:
        if site.hidden:
            site.outlet_link = staticmethod(outlet_link)
    pool = ThreadPoolExecutor(max_workers=len(sites) + 4, thread_name_prefix="feed")
    from lite import extras as extras_mod  # here, not at the top: it imports this module
    from lite import menu as menu_mod
    from lite import msn as msn_mod
    from lite import scores as scores_mod
    from lite import scorecard as scorecard_mod
    from lite import latest as latest_mod
    extras_fetcher = Fetcher()
    scorecard_fetcher = Fetcher(per_minute=30)
    extras_lock = threading.Lock()
    refreshing = threading.Lock()
    last_feed_visit = [0.0]

    def log(message, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%d/%b/%Y %H:%M:%S"), message % args))

    first_seen = fresh_mod.FirstSeen(os.path.join(ROOT, "first_seen.json"))
    fast_lane = latest_mod.FastLane(sites, Fetcher(per_minute=30), log)
    scores = scores_mod.Scores(Fetcher(per_minute=20), os.path.join(ROOT, "scores_state.json"), log)

    def front_data(site):
        return caches[site.slug].get("front", FRONT_TTL, lambda: {
            "front": first_seen.stamp(site.slug, dedupe_front(site.front())), "fetched": time.time()})

    def load_front(site):
        try:
            return front_data(site)["front"]
        except Exception as exc:
            log("feed: %s front failed: %r", site.slug, exc)
            return None

    def build_feed_now(max_wait=None):
        """Build the newsstand from every outlet's front page (loaded in parallel) and cache it. With `max_wait`,
        outlets still loading after that many seconds are left out; they keep loading for the next build."""
        futures = [pool.submit(load_front, site) for site in sites]
        done, pending = wait(futures, timeout=max_wait)
        fronts = [(site, future.result()) for site, future in zip(sites, futures) if future in done]
        ok = [(site, fast_lane.merge(site, front)) for site, front in fronts if front]
        if not ok:
            raise RuntimeError("no outlet loaded")
        data = build_newsstand(ok), [site for site, front in fronts if not front], time.time()
        # A partial feed is stored as already due for a refresh, so the next visit fills in the gaps.
        hub_cache.put("feed", data, time.time() - FRONT_TTL if pending else None)
        hub_cache.put("fronts", ok)
        threading.Thread(target=refresh_extras, args=(ok,), daemon=True).start()
        return data

    def refresh_extras(fronts):
        """Trending searches, weather and markets, with story counts from the fronts just loaded. Each part keeps its last good
        value when its source fails."""
        if not extras_lock.acquire(blocking=False):
            return
        try:
            old = (hub_cache.peek("extras") or (0, {}))[1]
            new = dict(old)

            def attempt(name, make):
                try:
                    new[name] = make()
                except Exception as exc:
                    log("extras: %s failed: %r", name, exc)
            attempt("trends", lambda: {geo: extras_mod.google_trends(extras_fetcher, geo)
                                       for geo, _ in extras_mod.TREND_GEOS})
            usual = [(site, front) for site, front in fronts if site in usual_sites]  # counts match what most see
            attempt("searches", lambda: extras_mod.trending_searches(new.get("trends") or {}, usual))
            attempt("weather", lambda: extras_mod.seattle_weather(extras_fetcher))
            attempt("markets", lambda: extras_mod.markets(extras_fetcher))
            hub_cache.put("extras", new)
        finally:
            extras_lock.release()

    def current_extras():
        hit = hub_cache.peek("extras")
        return hit[1] if hit else {}

    def coverage_for(site, title, listed):
        hit = hub_cache.peek("fronts")
        try:
            return extras_mod.same_story(title, [(s, f) for s, f in hit[1] if s in listed], site.slug) if hit else []
        except Exception as exc:
            log("coverage failed: %r", exc)
            return []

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

    def feed_view(minutes, listed):
        """The feed as current_feed() gives it, for the `listed` outlets, with only stories from the last `minutes`
        when that's set."""
        stands, failed, fetched = current_feed()
        failed = [site for site in failed if site in listed]
        hit = hub_cache.peek("fronts")
        if minutes and hit:
            return (build_newsstand([(s, f) for s, f in hit[1] if s in listed], fresh_mod.cutoff_for(minutes)),
                    failed, fetched)
        return [(site, stories) for site, stories in stands if site in listed], failed, fetched

    def search_all(query, listed):
        """{"items": [(site, story)], "slow": [outlets whose own search didn't answer in time]}, over the `listed`
        outlets."""
        words = search_words(query)
        fronts = {site: pool.submit(load_front, site) for site in listed}
        searches = {site: pool.submit(site.search, query, 1) for site in listed if site.search}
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

    def fresh_view(listed, minutes):
        """The home page's "Latest" card and carousel pool, and the newest story's time (lite/latest.py)."""
        hit = hub_cache.peek("fronts")
        fronts = hit[1] if hit else []
        try:
            stories = latest_mod.newest(fronts, listed, fresh_mod.cutoff_for(minutes))
            return {"latest": stories[:latest_mod.LATEST_CARD],
                    "newest": latest_mod.when_ts(stories[0][1]) if stories else 0, "all": stories}
        except Exception as exc:
            log("latest failed: %r", exc)
            return {}

    def keep_fast_lane():
        """Reads the fast outlets' RSS feeds every minute while the home page is in use; anything new rebuilds it."""
        while True:
            if time.time() - last_feed_visit[0] < FEED_WARM_WHILE_USED or not fast_lane.items:
                try:
                    if fast_lane.poll() and hub_cache.peek("fronts"):
                        refresh_in_background()
                except Exception as exc:
                    log("fast lane failed: %r", exc)
            time.sleep(latest_mod.FAST_EVERY)

    def keep_feed_warm():
        """Runs for the life of the server: builds the feed once at start, then keeps it fresh while in use, and
        reads the front pages now and then even when not, so undated stories' first-seen times stay close."""
        first = True
        last_build = 0.0
        while True:
            if (first or time.time() - last_feed_visit[0] < FEED_WARM_WHILE_USED
                    or time.time() - last_build >= FEED_IDLE_EVERY - 5):
                last_build = time.time()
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
            if path != "/unlock":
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
                cookie = (f"{AUTH_COOKIE}={AUTH_TOKEN}; Max-Age={AUTH_COOKIE_DAYS * 86400}; "
                          f"Path=/; HttpOnly; SameSite=Lax{secure}")
                return self.send_body(b"", "text/plain", 303, extra_headers={"Location": next_path, "Set-Cookie": cookie})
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
            if path in APP_FILES:
                data, content_type = APP_FILES[path]
                return self.send_body(data, content_type, max_age=86400)
            if not self.is_unlocked():
                return self.send_html(render_pin(safe_next(self.path)), 401)
            if path == "/":
                # Not stored for long: the page changes when the feed or MSN switch is flipped.
                minutes, listed = self.fresh_minutes(), self.listed()
                if self.msn_on():
                    return self.respond(None, lambda: msn_mod.render(listed, *feed_view(minutes, listed),
                                                                     extras=current_extras(), minutes=minutes,
                                                                     scores=scores.snapshot(),
                                                                     fresh=fresh_view(listed, minutes)),
                                        0, "Couldn't load the news. Pull to refresh.")
                if not self.feed_on():
                    return self.send_html(render_landing(listed))
                return self.respond(None, lambda: render_feed(listed, *feed_view(minutes, listed),
                                                              extras=current_extras(), minutes=minutes), 0,
                                    "Couldn't load the news feed. Pull to refresh.")
            if path == "/search":
                return self.global_search(urllib.parse.parse_qs(url.query))
            if path == "/menu":
                try:
                    stands = feed_view(self.fresh_minutes(), self.listed())[0]
                except Exception:
                    stands = []
                return self.send_html(menu_mod.render_menu(self.listed(), stands, current_extras(),
                                                           self.msn_on(), self.feed_on(), self.more_on()))
            if path.startswith("/section/"):
                # A section's own page: the MSN layout with only that group's outlets.
                listed, minutes = self.listed(), self.fresh_minutes()
                slug = path[len("/section/"):].strip("/")
                group = next((s.group for s in listed if msn_mod.section_slug(s.group) == slug), None)
                if not group:
                    return self.send_html(render_error(None, "There's no such section."), 404)
                members = [s for s in listed if s.group == group]
                return self.respond(None, lambda: msn_mod.render(
                    listed, *feed_view(minutes, members), extras=current_extras(), minutes=minutes,
                    scores=scores.snapshot() if group == "Sports" else None,
                    fresh=fresh_view(members, minutes), section=group), 0, "Couldn't load this section right now.")
            if path in ("/latest", "/newcount"):
                listed, minutes = self.listed(), self.fresh_minutes()
                slug = urllib.parse.parse_qs(url.query).get("section", [""])[0]
                if slug:
                    listed = [s for s in listed if msn_mod.section_slug(s.group) == slug] or listed
                try:
                    current_feed()  # counts as a visit, and refreshes the feed when it's due
                except Exception as exc:
                    log("feed for %s failed: %r", path, exc)
                view = fresh_view(listed, minutes if path == "/latest" else 0)
                if path == "/newcount":
                    since = urllib.parse.parse_qs(url.query).get("since", ["0"])[0]
                    try:
                        since = float(since)
                    except ValueError:
                        since = 0
                    hit = hub_cache.peek("fronts")
                    n = latest_mod.count_newer(hit[1] if hit else [], listed, since) if since else 0
                    return self.send_body(str(min(n, 99)).encode(), "text/plain; charset=utf-8")
                if path == "/latest":
                    return self.send_html(latest_mod.render_latest((view.get("all") or [])[:latest_mod.LATEST_PAGE],
                                                                   minutes, view.get("newest")))
            if path == "/scores":
                # The MSN page's score cards, asked for every 30 s while a game is on.
                return self.send_html(scores_mod.fragment(scores.snapshot()))
            card = re.fullmatch(r"/cricket/(\d{1,9})/(\d{1,12})", path)
            if card:
                # A lite scorecard for a cricket match (the India card links here). Finished matches are kept
                # for 10 minutes; anything else for 30 s, since the page refetches every 30 s while play is on.
                league, event = card.groups()
                known = scores.match(f"cricket:{event}")
                ttl = 600 if known and known.get("state") == "post" else 30
                return self.respond(None, lambda: scorecard_mod.render(hub_cache.get(
                    f"scorecard:{league}:{event}", ttl, lambda: scorecard_fetcher.json(
                        scorecard_mod.SUMMARY_URL.format(league=league, event=event))), page_html, known), 0,
                    "Couldn't load this scorecard right now.", original=(known or {}).get("link"))
            if path == "/random":
                try:
                    st = menu_mod.random_story(feed_view(self.fresh_minutes(), self.listed())[0])
                except Exception:
                    st = None
                return self.redirect(st["link"] if st else "/")
            if path == "/share":
                # The phone's Share menu (MANIFEST's share_target): open the shared link in the reader.
                link = shared_link(urllib.parse.parse_qs(url.query))
                return self.redirect("/go/" + urllib.parse.quote(link, safe=SHARED_SAFE)) if link else self.send_html(
                    render_error(None, "There was no web address in what was shared."), 400)
            if path.startswith("/go/") or path == "/go":
                # /go/<article URL> (or /go?url=...): open any article in the reader that handles its site.
                target = self.path[len("/go/"):] if path.startswith("/go/") else \
                    urllib.parse.parse_qs(url.query).get("url", [""])[0]
                link = resolve_link(target, self.listed())
                return self.redirect(link) if link else self.send_html(
                    render_error(None, "That isn't a web address News Lite can open."), 400)
            if path in ("/feed", "/msn", "/more"):
                on = urllib.parse.parse_qs(url.query).get("on", ["1"])[0] == "1"
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                name = {"/feed": FEED_COOKIE, "/msn": MSN_COOKIE, "/more": MORE_COOKIE}[path]
                return self.send_body(b"", "text/plain", 303, extra_headers={
                    "Location": "/",
                    "Set-Cookie": f"{name}={int(on)}; Max-Age={AUTH_COOKIE_DAYS * 86400}; "
                                  f"Path=/; SameSite=Lax{secure}"})
            if path == "/fresh":
                # The "Any time ▾" picker: remember the choice, then go back to the page it was picked on.
                params = urllib.parse.parse_qs(url.query)
                minutes = fresh_mod.minutes_from(params.get("m", ["0"])[0])
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                return self.send_body(b"", "text/plain", 303, extra_headers={
                    "Location": safe_next(params.get("back", ["/"])[0]),
                    "Set-Cookie": f"{fresh_mod.COOKIE}={minutes}; Max-Age={AUTH_COOKIE_DAYS * 86400}; "
                                  f"Path=/; SameSite=Lax{secure}"})
            if path == "/unlock":
                return self.redirect("/")

            slug, _, rest = path.lstrip("/").partition("/")
            site = by_slug.get(slug)
            if site is None:
                return self.send_html(render_error(None, "Page not found."), 404)
            if (site.hidden or (site.extra and not self.more_on())) and not rest.startswith("read/"):
                return self.redirect("/")  # not listed here: the general reader, or a new outlet with the switch off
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
                if site.opens_on_site:
                    return self.redirect(original)
                live = bool(LIVE_PATH.search(source_path))
                from_feed = url.query == FEED_SUFFIX[1:]
                return self.respond(
                    site, lambda: self.article_page(site, cache, source_path, live, from_feed),
                    30 if live else 600, "Couldn't load this article.", original,
                    lambda: (self.feed_next if from_feed else self.up_next)(site, cache, source_path))
            if rest == "/search" and site.search:
                return self.search_page(site, cache, urllib.parse.parse_qs(url.query))
            self.send_html(render_error(site, "Page not found."), 404)

        def article_page(self, site, cache, source_path, live, from_feed):
            a = cache.get("a:" + source_path, LIVE_TTL if live else ARTICLE_TTL, lambda: site.article(source_path))
            if not a.get("image") and not site.hidden:
                a = dict(a, image=self.listing_picture(site, source_path))
            return render_article(site, a, (self.feed_next if from_feed else self.up_next)(site, cache, source_path),
                                  "/" if from_feed else None, coverage_for(site, a["title"], self.listed()))

        def listing_picture(self, site, source_path):
            """The picture the outlet's front page shows for this story (as last loaded), else ""."""
            hit = caches[site.slug].peek("front")
            here = (site.local_link(site.original(source_path)) or "").rstrip("/")
            for _, stories in ((hit[1]["front"]["sections"] if hit else None) or []):
                for st in stories:
                    if st["link"].rstrip("/") == here:
                        return st.get("lead_image") or st.get("image") or ""
            return ""

        def front_data(self, site, cache):
            return front_data(site)

        def front_page(self, site, cache):
            data = self.front_data(site, cache)
            return render_front(site, data["front"], data["fetched"], self.fresh_minutes())

        def up_next(self, site, cache, source_path):
            """(section, story) after this article in the outlet's front-page order, or None when the article
            isn't on the front page (opened from search, a related list or an in-article link)."""
            try:
                sections = self.front_data(site, cache)["front"]["sections"]
            except Exception:
                return None  # the article is still worth showing without it
            here = site.local_link(site.original(source_path))
            order = [(name, st) for name, stories in sections for st in stories]
            for i, (_, st) in enumerate(order):
                if st["link"] == here:
                    return next((x for x in order[i + 1:] if readable(site, x[1]["link"])), None)
            return None

        def feed_on(self):
            return self.cookie_on(FEED_COOKIE)

        def more_on(self):
            """Whether this device lists the outlets added on 2026-11-19: its "More outlets" switch, else the default."""
            return self.switch_on(MORE_COOKIE, MORE_OUTLETS_DEFAULT)

        def msn_on(self):
            """Whether the home page uses the MSN layout: this device's MSN switch, else the default (on)."""
            return self.switch_on(MSN_COOKIE, MSN_DEFAULT)

        def switch_on(self, name, default):
            cookies = http.cookies.SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except http.cookies.CookieError:
                return default
            morsel = cookies.get(name)
            return morsel.value == "1" if morsel else default

        def listed(self):
            return sites if self.more_on() else base_sites

        def fresh_minutes(self):
            """The picker's choice: only stories from the last this many minutes (0 = any time)."""
            cookies = http.cookies.SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except http.cookies.CookieError:
                return 0
            morsel = cookies.get(fresh_mod.COOKIE)
            return fresh_mod.minutes_from(morsel.value if morsel else 0)

        def cookie_on(self, name):
            cookies = http.cookies.SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except http.cookies.CookieError:
                return False
            morsel = cookies.get(name)
            return morsel is not None and morsel.value == "1"

        def feed_next(self, site, cache, source_path):
            """(outlet name, story) after this article on the home page as last shown: the next card in its
            row, after the last one the next outlet's first story."""
            try:
                minutes, listed = self.fresh_minutes(), self.listed()
                hit = hub_cache.peek("feed")  # the page the reader saw, however old
                stands = (feed_view(minutes, listed)[0] if minutes or not hit
                          else [(s, sts) for s, sts in hit[1][0] if s in listed])
            except Exception:
                return None
            here = site.local_link(site.original(source_path))
            order = [(stand_site, st) for stand_site, stories in stands for st in stories]
            for i, (_, st) in enumerate(order):
                if st["link"] == here:
                    for nxt_site, nxt in order[i + 1:]:
                        if readable(nxt_site, nxt["link"]):
                            return nxt_site.name, dict(nxt, link=nxt["link"] + FEED_SUFFIX)
                    return None
            return None

        def global_search(self, params):
            query = " ".join(params.get("q", [""])[0].replace("/", " ").split())[:80]
            listed = self.listed()
            if not search_words(query):
                return self.send_html(render_global_search(listed, query, extras=current_extras()))
            key = f"search:{len(listed)}:" + " ".join(search_words(query))  # with or without the new outlets
            self.respond(None, lambda: render_global_search(listed, query, hub_cache.get(
                key, FRONT_TTL, lambda: search_all(query, listed)), current_extras()),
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

        def respond(self, site, build, max_age, error, original=None, next_of=None):
            """`next_of`: for an article, a function giving its Up next, shown on the error page too so that a
            story the reader can't show doesn't end the Next chain."""
            def nxt():
                try:
                    return next_of() if next_of else None
                except Exception:
                    return None
            try:
                body = build()
            except UpstreamBusy:
                return self.send_html(render_error(site, "Too many requests right now. Try again in a minute.",
                                                   None, nxt()), 429)
            except NotAvailable as exc:
                return self.send_html(render_error(site, str(exc), original, nxt()), 404)
            except NotAnArticle as exc:
                self.log_error("%s: not an article (%s)", self.path, exc)
                return self.send_html(render_error(
                    site, f"This link goes to a {site.name} topic or product page, which the reader doesn't show.",
                    original, nxt()), 404)
            except urllib.error.HTTPError as exc:
                if exc.code in (404, 410):
                    return self.send_html(render_error(site, "This story isn't available anymore.", original, nxt()),
                                          404)
                self.log_error("%s failed: %r", self.path, exc)
                return self.send_html(render_error(site, error, original, nxt()), 502)
            except Exception as exc:
                self.log_error("%s failed: %r", self.path, exc)
                return self.send_html(render_error(site, error, original, nxt()), 502)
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
                             "script-src 'unsafe-inline'; connect-src 'self'; manifest-src 'self'; base-uri 'none'; "
                             "form-action 'self'; frame-ancestors 'none'")  # connect-src: the ☰ menu loads from /menu
            self.send_header("Vary", "Cookie")  # pages change with the layout switches and the time picker
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Robots-Tag", "noindex, nofollow")  # personal mirror; keep it out of search engines
            if status == 429:
                self.send_header("Retry-After", "60")
            self.end_headers()
            if not getattr(self, "head_only", False):
                self.wfile.write(data)

    Handler.keep_feed_warm = staticmethod(keep_feed_warm)
    Handler.keep_scores = staticmethod(scores.run)
    Handler.keep_fast_lane = staticmethod(keep_fast_lane)
    return Handler


class Server(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second copy bind a port that is already in use (requests then go to either), so
    # copies started by the supervisor piled up: hundreds by 2026-11-08. Without it a second copy fails at start.
    allow_reuse_address = os.name != "nt"


def serve(sites, host, port):
    """Run the hub (landing page plus every outlet under /<slug>/) until interrupted."""
    if sys.stderr is None:  # pythonw with nowhere to write
        sys.stderr = open(os.devnull, "w")
    handler = make_handler(sites)
    server = Server((host, port), handler)
    threading.Thread(target=handler.keep_feed_warm, daemon=True, name="feed-warmer").start()
    threading.Thread(target=handler.keep_scores, daemon=True, name="scores").start()
    threading.Thread(target=handler.keep_fast_lane, daemon=True, name="fast-lane").start()
    server.daemon_threads = True
    print(f"News Lite on http://{host}:{port}/ with {', '.join('/' + s.slug + '/' for s in sites)} "
          f"(PIN lock {'on' if PIN else 'OFF'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
