"""Outlets read only from their RSS feeds: their article pages answer automated requests with a bot challenge,
but they serve a full-text feed openly to feed readers. Such an outlet shows what its feed has (its newest
posts); older links open on the original site. Feeds carry no recommendations, so there are no related lists.

- LoyaltyLobby (Cloudflare challenge on its pages; /feed/ has the ~14 newest posts)
- TheStreet (DataDome on its pages; /.rss/full/ has the 50 newest stories)
- Axios (Cloudflare challenge on its pages; api.axios.com/feed/ has the ~100 newest stories in full)
"""

import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from lite.core import FRONT_TTL, NotAvailable, Site, clean_html, plain_text, story

NS = {"content": "http://purl.org/rss/1.0/modules/content/", "dc": "http://purl.org/dc/elements/1.1/",
      "media": "http://search.yahoo.com/mrss/"}


def first_image(content):
    img = BeautifulSoup(content, "lxml").find("img")
    return (img.get("src") or "") if img else ""


class FeedOnlySite(Site):
    feed_url = ""
    post_path = re.compile(r"/.+")  # paths of the outlet's articles
    body_drop = ()
    junk_text = None

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.posts = {}      # source path -> the feed item's fields
        self.loaded = 0

    @property
    def hosts(self):
        host = urllib.parse.urlsplit(self.origin).netloc
        return {host, host.removeprefix("www."), "www." + host.removeprefix("www.")}

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in self.hosts and self.post_path.fullmatch(parts.path):
            return parts.path
        return None

    def feed(self):
        """The feed's posts, newest first; reloaded at most every FRONT_TTL seconds."""
        with self.lock:
            if time.time() - self.loaded < FRONT_TTL and self.posts:
                return list(self.posts.values())
        xml = self.fetcher.get(self.feed_url, accept="application/rss+xml, application/xml;q=0.9, */*;q=0.8")[1]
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
            media = item.find("media:content", NS)
            if media is None:
                media = item.find("enclosure")
            image = first_image(content) or (media.get("url") if media is not None else "") or ""
            posts[path] = {"path": path, "title": plain_text(item.findtext("title")), "content": content,
                           "summary": plain_text(item.findtext("description")).removesuffix("[…]").strip(),
                           "byline": plain_text(item.findtext("dc:creator", namespaces=NS) or item.findtext("author")),
                           "published": published, "kicker": categories[0] if categories else "",
                           "image": image, "image_in_body": bool(first_image(content))}
        with self.lock:
            self.posts.update(posts)  # keep older posts we've seen, so links from the list keep working
            self.loaded = time.time()
            return [self.posts[p] for p in posts]

    front_skip = None  # regex for post paths kept off the front page

    def front(self):
        stories = []
        for post in self.feed():
            if self.front_skip and self.front_skip.search(post["path"]):
                continue
            st = story(post["title"], self.local_link(self.origin + post["path"]), image=post["image"],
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
            raise NotAvailable(f"{self.name} only shares its newest stories with readers like this one, "
                               "and this one isn't among them.")
        return {
            "title": post["title"],
            "dek": "",
            "byline": post["byline"],
            "published": post["published"],
            "image": "" if post["image_in_body"] else post["image"],
            "caption": "",
            "body": clean_html(post["content"], self.origin, self.local_link, drop=self.body_drop,
                               junk_text=self.junk_text),
            "source": self.origin + path,
            "kicker": post["kicker"],
            "related": [],
        }


class LoyaltyLobby(FeedOnlySite):
    key = "loyaltylobby"
    slug = "loyaltylobby"
    name = "LoyaltyLobby"
    brand = "LoyaltyLobby"
    tagline = "Hotel and airline loyalty news"
    accent = "#b8322a"
    origin = "https://loyaltylobby.com"
    group = "Points & travel"
    feed_url = origin + "/feed/"
    post_path = re.compile(r"/\d{4}/\d{2}/\d{2}/[a-z0-9-]+/?")
    body_drop = ["[class*=wp-block-buttons]", "[class*=apply]"]
    # Feed footers: "The post … appeared first on LoyaltyLobby."
    junk_text = re.compile(r"(?i)appeared first on loyaltylobby|^related posts:")


class TheStreet(FeedOnlySite):
    key = "thestreet"
    slug = "thestreet"
    name = "TheStreet"
    brand = "TheStreet"
    tagline = "Markets and investing news (newest stories)"
    accent = "#0a7d3e"
    origin = "https://www.thestreet.com"
    group = "Finance"
    feed_url = origin + "/.rss/full/"
    front_skip = re.compile(r"^/deals/")  # shopping deals
    # Stories: /<section>[/<subsection>]/<slug>; section index pages have a single part
    post_path = re.compile(r"/[a-z0-9-]+(?:/[a-z0-9-]+)*/[a-z0-9]+(?:-[a-z0-9]+){2,}")
    body_drop = ["[class*=newsletter]", "[class*=related]", "[class*=video]"]
    junk_text = re.compile(r"(?i)^(?:related:|sign up for|get the latest|this story was originally published)")


class Axios(FeedOnlySite):
    key = "axios"
    slug = "axios"
    name = "Axios"
    brand = "Axios"
    tagline = "Smart, brief news (newest stories)"
    accent = "#1a5fd6"
    origin = "https://www.axios.com"
    group = "News"
    feed_url = "https://api.axios.com/feed/"
    # National stories /<yyyy>/<mm>/<dd>/<slug>; local editions /local/<city>/<yyyy>/<mm>/<dd>/<slug>
    post_path = re.compile(r"(?:/local/[a-z-]+)?/\d{4}/\d{2}/\d{2}/[a-z0-9-]+/?")
    body_drop = ["[class*=newsletter]"]
    junk_text = re.compile(r"(?i)^(?:go deeper:?$|sign up for axios)")
