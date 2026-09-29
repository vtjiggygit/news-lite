"""The Seattle Times, headlines only: its front page is its public RSS feeds (the main feed plus local news).

The Times has a metered paywall. Its article pages carry the full text and a script hides it once a reader
passes the free-article limit, so showing that text here would get around the paywall. Instead a story
opens as its headline, photo and the summary the feed publishes, with a link to read it on seattletimes.com.
"""

import html
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from lite.core import FRONT_TTL, NotAvailable, Site, plain_text, story

ORIGIN = "https://www.seattletimes.com"
FEEDS = [("Top stories", ORIGIN + "/feed/"), ("Local news", ORIGIN + "/seattle-news/feed/")]
NS = {"dc": "http://purl.org/dc/elements/1.1/"}
# Stories: /<section>/[<subsection>/]<slug>/ with a slug of three or more words
POST_PATH = re.compile(r"/[a-z-]+/(?:[a-z-]+/)?[a-z0-9]+(?:-[a-z0-9]+){2,}/?")
NOT_POSTS = {"tag", "author", "type", "games-crossword-mini", "subscribe", "wp-content"}
PLACEHOLDER_IMAGE = "st-meta-facebook"  # the site logo, used when a story has no photo


def sized(url, size):
    """The Times' images take a ?d=<width>x<height> size."""
    return re.sub(r"\?d=\d+x\d+", f"?d={size}", url) if url else ""


class SeattleTimes(Site):
    key = "seattletimes"
    slug = "seattletimes"
    name = "The Seattle Times"
    brand = "Seattle Times"
    tagline = "Seattle news (headlines; stories open on its site)"
    accent = "#1a4f8b"
    origin = ORIGIN
    group = "Seattle"

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.posts = {}      # source path -> feed item fields, kept so links from older lists still open
        self.sections = []   # [(name, [path])] from the latest load
        self.loaded = 0

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc not in ("www.seattletimes.com", "seattletimes.com") or not POST_PATH.fullmatch(parts.path):
            return None
        return None if parts.path.strip("/").split("/")[0] in NOT_POSTS else parts.path

    def load(self):
        with self.lock:
            if time.time() - self.loaded < FRONT_TTL and self.sections:
                return
        sections, posts = [], {}
        for name, url in FEEDS:
            xml = self.fetcher.get(url, accept="application/rss+xml, application/xml;q=0.9, */*;q=0.8")[1]
            paths = []
            for item in ET.fromstring(xml).findall("./channel/item"):
                path = self.read_path(item.findtext("link"))
                if not path or path in posts:
                    continue
                description = BeautifulSoup(item.findtext("description") or "", "lxml")
                img = description.find("img")
                image = img.get("src") if img and PLACEHOLDER_IMAGE not in (img.get("src") or "") else ""
                try:
                    published = parsedate_to_datetime(item.findtext("pubDate"))
                except (TypeError, ValueError):
                    published = None
                categories = [c.strip() for c in (item.findtext("category") or "").split(",") if c.strip()]
                posts[path] = {"title": plain_text(item.findtext("title")), "summary": description.get_text(" ", strip=True),
                               "image": image, "published": published, "kicker": categories[0] if categories else "",
                               "byline": plain_text(item.findtext("dc:creator", namespaces=NS))}
                paths.append(path)
            sections.append((name, paths))
        with self.lock:
            self.posts.update(posts)
            self.sections = sections
            self.loaded = time.time()

    def front(self):
        self.load()
        sections = []
        for name, paths in self.sections:
            stories = []
            for path in paths:
                post = self.posts[path]
                st = story(post["title"], self.local_link(ORIGIN + path), image=sized(post["image"], "400x250"),
                           summary=post["summary"], published=post["published"], kicker=post["kicker"])
                st["lead_image"] = sized(post["image"], "1000x600")
                stories.append(st)
            if stories:
                sections.append((name, stories))
        return {"sections": sections}

    def article(self, path):
        with self.lock:
            post = self.posts.get(path)
        if post is None:
            self.load()
            with self.lock:
                post = self.posts.get(path)
        if post is None:
            raise NotAvailable("Seattle Times stories open on its own site (it has a paywall); "
                               "this one isn't in its recent feeds.")
        source = ORIGIN + path
        body = (f"<p>{html.escape(post['summary'])}</p>" if post["summary"] else "") + (
            f'<p><a href="{html.escape(source)}" target="_blank" rel="noopener noreferrer">'
            "<strong>Read the full story on The Seattle Times ↗</strong></a></p>"
            "<p><em>The Seattle Times limits free articles, so its stories open on its own site.</em></p>")
        return {
            "title": post["title"],
            "dek": "",
            "byline": post["byline"],
            "published": post["published"],
            "image": sized(post["image"], "1200x630"),
            "caption": "",
            "body": body,
            "source": source,
            "kicker": post["kicker"],
            "related": [],
        }
