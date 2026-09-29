"""LoyaltyLobby, read from its RSS feed (/feed/), which carries the full text of its latest posts.

The site's pages answer automated requests with a Cloudflare bot challenge, but it serves the feed openly
to feed readers, so this outlet shows what the feed has: about the 14 newest posts. Older posts link to the
original site. The feed has no recommendations, so there is no related section.
"""

import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from lite.core import FRONT_TTL, NotAvailable, Site, clean_html, plain_text, story

ORIGIN = "https://loyaltylobby.com"
FEED = ORIGIN + "/feed/"
NS = {"content": "http://purl.org/rss/1.0/modules/content/", "dc": "http://purl.org/dc/elements/1.1/"}
POST_PATH = re.compile(r"/\d{4}/\d{2}/\d{2}/[a-z0-9-]+/?")
BODY_DROP = ["[class*=wp-block-buttons]", "[class*=apply]"]
# Feed footers: "The post … appeared first on LoyaltyLobby."
JUNK = re.compile(r"(?i)appeared first on loyaltylobby|^related posts:")


def first_image(content):
    img = BeautifulSoup(content, "lxml").find("img")
    return (img.get("src") or "") if img else ""


class LoyaltyLobby(Site):
    key = "loyaltylobby"
    slug = "loyaltylobby"
    name = "LoyaltyLobby"
    brand = "LoyaltyLobby"
    tagline = "Hotel and airline loyalty news"
    accent = "#b8322a"
    origin = ORIGIN
    group = "Points & travel"

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.posts = {}      # source path -> the feed item's fields
        self.loaded = 0

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc in ("loyaltylobby.com", "www.loyaltylobby.com") and POST_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def feed(self):
        """The feed's posts, newest first; reloaded at most every FRONT_TTL seconds."""
        with self.lock:
            if time.time() - self.loaded < FRONT_TTL and self.posts:
                return list(self.posts.values())
        xml = self.fetcher.get(FEED, accept="application/rss+xml, application/xml;q=0.9, */*;q=0.8")[1]
        posts = {}
        for item in ET.fromstring(xml).findall("./channel/item"):
            path = self.read_path(item.findtext("link"))
            if not path:
                continue
            content = item.findtext("content:encoded", namespaces=NS) or ""
            try:
                published = parsedate_to_datetime(item.findtext("pubDate"))
            except (TypeError, ValueError):
                published = None
            categories = [c.text for c in item.findall("category") if c.text]
            posts[path] = {"path": path, "title": plain_text(item.findtext("title")), "content": content,
                           "summary": plain_text(item.findtext("description")).removesuffix("[…]").strip(),
                           "byline": plain_text(item.findtext("dc:creator", namespaces=NS)),
                           "published": published, "kicker": categories[0] if categories else "",
                           "image": first_image(content)}
        with self.lock:
            self.posts.update(posts)  # keep older posts we've seen, so links from the list keep working
            self.loaded = time.time()
            return [self.posts[p] for p in posts]

    def front(self):
        stories = []
        for post in self.feed():
            st = story(post["title"], self.local_link(ORIGIN + post["path"]), image=post["image"],
                       summary=post["summary"], published=post["published"], kicker=post["kicker"])
            st["lead_image"] = post["image"]
            stories.append(st)
        return {"sections": [("Latest", stories)]}

    def article(self, path):
        with self.lock:
            post = self.posts.get(path)
        if post is None:
            self.feed()
            with self.lock:
                post = self.posts.get(path)
        if post is None:
            raise NotAvailable("LoyaltyLobby only shares its newest posts with readers like this one, "
                               "and this one isn't among them.")
        return {
            "title": post["title"],
            "dek": "",
            "byline": post["byline"],
            "published": post["published"],
            "image": "",  # the post's first photo is already at the top of its body
            "caption": "",
            "body": clean_html(post["content"], ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK),
            "source": ORIGIN + path,
            "kicker": post["kicker"],
            "related": [],
        }
