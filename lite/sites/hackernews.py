"""Hacker News. The front page is HN's own (its API's ranked top stories); a story opens the page it links to
through the general reader (lite/sites/web.py), under the HN score and comment count, followed by the top
comments. Ask HN and other text posts show their text. Pages the general reader can't show (paywalls, PDFs,
sites that turn readers away) get a link to the original instead."""

import html
import time
from datetime import datetime, timezone
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from lite.core import NotAnArticle, NotAvailable, Site, clean_html, plain_text, story
from lite.sites.web import Web

API = "https://hacker-news.firebaseio.com/v0"
FRONT_COUNT = 30
TOP_COMMENTS = 5


def posted(item):
    return datetime.fromtimestamp(item.get("time", time.time()), timezone.utc)


def ago_text(seconds):
    hours = int(seconds // 3600)
    return f"{hours}h ago" if hours else f"{max(1, int(seconds // 60))}m ago"


class HackerNews(Site):
    key = "hackernews"
    slug = "hn"
    name = "Hacker News"
    brand = "Hacker News"
    tagline = "What programmers and founders are reading"
    accent = "#ff6600"
    origin = "https://news.ycombinator.com"
    group = "Tech"

    def __init__(self):
        super().__init__()
        # HN's API takes one request per story or comment (31 for the front page, up to 9 for an article),
        # so it gets a larger share than outlets that answer with one page.
        self.fetcher.per_minute = 300
        self.web = Web()

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc != "news.ycombinator.com":
            return None
        if parts.path == "/item":
            item_id = urllib.parse.parse_qs(parts.query).get("id", [""])[0]
            return f"/item/{item_id}" if item_id.isdigit() else None
        segments = parts.path.strip("/").split("/")
        return parts.path if len(segments) == 2 and segments[0] == "item" and segments[1].isdigit() else None

    def original(self, source_path):
        return f"{self.origin}/item?id={source_path.rsplit('/', 1)[-1]}"

    def item(self, item_id):
        return self.fetcher.json(f"{API}/item/{item_id}.json") or {}

    def front(self):
        ids = self.fetcher.json(f"{API}/topstories.json")[:FRONT_COUNT]
        with ThreadPoolExecutor(10) as pool:
            items = list(pool.map(self.item, ids))
        stories = []
        for item in items:
            if item.get("type") != "story" or item.get("dead") or item.get("deleted"):
                continue
            host = urllib.parse.urlsplit(item.get("url") or "").netloc.removeprefix("www.")
            st = story(item.get("title"), f"/{self.slug}/read/item/{item['id']}",
                       summary=f"{item.get('score', 0)} points · {item.get('descendants', 0)} comments"
                               + (f" · {host}" if host else ""),
                       published=posted(item), kicker=host or "news.ycombinator.com")
            stories.append(st)
        return {"sections": [("Top stories", stories)]} if stories else {"sections": []}

    def comments(self, item):
        with ThreadPoolExecutor(TOP_COMMENTS) as pool:
            kids = list(pool.map(self.item, (item.get("kids") or [])[:TOP_COMMENTS + 3]))
        shown = [k for k in kids if k.get("text") and not k.get("deleted") and not k.get("dead")][:TOP_COMMENTS]
        if not shown:
            return ""
        parts = ["<h2>Top comments on Hacker News</h2>"]
        for k in shown:
            text = clean_html(f"<div>{k['text']}</div>", self.origin, self.local_link)
            parts.append(f"<blockquote><p><strong>{html.escape(k.get('by') or '')}</strong> · "
                         f"{ago_text(time.time() - k.get('time', time.time()))}</p>{text}</blockquote>")
        return "".join(parts)

    def article(self, path):
        item_id = path.rsplit("/", 1)[-1]
        item = self.item(item_id)
        if not item or item.get("type") not in ("story", "job", "poll"):
            raise NotAnArticle(path)
        discussion = self.original(path)
        meta = (f'<p><a href="{discussion}">{item.get("score", 0)} points · {item.get("descendants", 0)} comments '
                f'on Hacker News ↗</a></p>')
        url = item.get("url")
        a = None
        if url:
            web_path = self.web.read_path(url)
            try:
                a = self.web.article(web_path) if web_path else None
            except (NotAvailable, NotAnArticle, OSError, ValueError) as exc:
                note = str(exc) if isinstance(exc, NotAvailable) else "News Lite can't show this page."
                host = urllib.parse.urlsplit(url).netloc.removeprefix("www.")
                meta += f'<p>{html.escape(note)} <a href="{html.escape(url)}">Open it on {html.escape(host)} ↗</a></p>'
        body = meta + (a["body"] if a else clean_html(f"<div>{item.get('text') or ''}</div>", self.origin, self.local_link))
        return {
            "title": plain_text(item.get("title")),
            "dek": a["dek"] if a else "",
            "byline": (a or {}).get("byline") or "",
            "published": (a or {}).get("published") or posted(item),
            "image": (a or {}).get("image") or "",
            "caption": "",
            "body": body + self.comments(item),
            "source": url or discussion,
            "kicker": (a or {}).get("kicker") or "Hacker News",
            "related": [],
        }
