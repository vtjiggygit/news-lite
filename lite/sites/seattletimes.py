"""The Seattle Times. Its front page is its public RSS feeds (the homepage carries no story links).

The Times has a metered paywall that is enforced in the reader's browser. Full stories are shown only
while the owner's own subscriber login is configured: "seattletimes_cookie" in settings.local.json (the
sessionToken and st_subscriberdata cookies from a signed-in browser), which is sent only to the Times.
Without it, or once that login expires, a story opens as its headline, photo and the summary the feed
publishes, with a link to read it on seattletimes.com. Recommendations are the "Most Read" list.
"""

import base64
import html
import json
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from lite.core import (FRONT_TTL, NotAnArticle, NotAvailable, Site, clean_html, link_stories, load_settings,
                       parse_time, plain_text, story)

ORIGIN = "https://www.seattletimes.com"
FEEDS = [("Top stories", ORIGIN + "/feed/"), ("Local news", ORIGIN + "/seattle-news/feed/"),
         ("Business", ORIGIN + "/business/feed/"), ("Sports", ORIGIN + "/sports/feed/")]
NS = {"dc": "http://purl.org/dc/elements/1.1/"}
# Stories: /<section>/[<subsection>/]<slug>/ with a slug of three or more words
POST_PATH = re.compile(r"/[a-z-]+/(?:[a-z-]+/)?[a-z0-9]+(?:-[a-z0-9]+){2,}/?")
NOT_POSTS = {"tag", "author", "type", "games-crossword-mini", "subscribe", "wp-content"}
PLACEHOLDER_IMAGE = "st-meta-facebook"  # the site logo, used when a story has no photo
BODY_DROP = ["[class*=most-read]", "[class*=ad-container]", "#userMessagingIn-story", "[class*=newsletter]",
             "[class*=embed-container]"]
JUNK = re.compile(r"(?i)^(?:sign up for|get the .{0,40}newsletter|listen to article|make us a preferred source)")
RELATED_LIMIT = 8


def sized(url, size):
    """The Times' images take a ?d=<width>x<height> size."""
    return re.sub(r"\?d=\d+x\d+", f"?d={size}", url) if url else ""


def login_expires(cookie):
    """When the subscriber login in `cookie` expires (from its sessionToken), or None if there isn't one."""
    m = re.search(r"(?:^|;\s*)sessionToken=([^;]+)", cookie or "")
    if not m:
        return None
    try:
        token = json.loads(base64.b64decode(m.group(1) + "=" * (-len(m.group(1)) % 4)))
        return datetime.strptime(token["expiration"], "%Y-%m-%d %H:%M:%S")
    except (ValueError, KeyError, TypeError):
        return None


class SeattleTimes(Site):
    key = "seattletimes"
    slug = "seattletimes"
    name = "The Seattle Times"
    brand = "Seattle Times"
    accent = "#1a4f8b"
    origin = ORIGIN
    group = "Seattle"

    def __init__(self):
        super().__init__()
        self.cookie = load_settings().get("seattletimes_cookie") or ""
        self.lock = threading.Lock()
        self.posts = {}      # source path -> feed item fields, kept so links from older lists still open
        self.sections = []   # [(name, [path])] from the latest load
        self.loaded = 0

    @property
    def subscribed(self):
        expires = login_expires(self.cookie)
        return bool(expires and expires > datetime.now())

    @property
    def tagline(self):
        return "Seattle news" if self.subscribed else "Seattle news (headlines; stories open on its site)"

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
        return self.full_story(path) if self.subscribed else self.summary(path)

    def full_story(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path, headers={"Cookie": self.cookie})
        soup = BeautifulSoup(page, "lxml")
        body = soup.select_one("#article-content")
        if body is None or len(body.get_text(strip=True)) < 150:
            if path in self.posts:  # a photo post or other page without story text: the feed's summary
                return self.summary(path)
            raise NotAnArticle(path)
        meta = {(m.get("property") or m.get("name")): m.get("content") for m in soup.find_all("meta")}
        byline = soup.select_one(".article-byline")
        byline = re.sub(r"^By\s+", "", byline.get_text(" ", strip=True)) if byline else ""
        section = soup.find("meta", property="article:section")
        return {
            "title": plain_text(meta.get("og:title")) or plain_text(str(soup.find("h1") or "")),
            "dek": "",
            "byline": byline,
            "published": parse_time(meta.get("article:published_time")),
            "image": sized(meta.get("og:image") or "", "1200x630"),
            "caption": "",
            "body": clean_html(body, ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK),
            "source": final_url.split("?")[0],
            "kicker": plain_text(section.get("content")) if section else "",
            "related": self.related(soup, path),
        }

    def related(self, soup, path):
        box = soup.select_one(".most-read-wrapper")
        if box is None:
            return []
        here = self.local_link(ORIGIN + path)
        stories = [st for st in link_stories(box, self.local_link, min_title=15, base=ORIGIN) if st["link"] != here]
        return [("Most Read", stories[:RELATED_LIMIT])] if stories else []

    def summary(self, path):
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
