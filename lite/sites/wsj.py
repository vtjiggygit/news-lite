"""The Wall Street Journal. Its pages turn away automated requests (DataDome), so News Lite never fetches them:
the front page comes from WSJ's public RSS feeds, and a story opens as wsj.com itself in a frame inside News Lite
(render_article's "embed"). The reader's own browser loads that frame, signed in to WSJ as they are, so a
subscriber sees the full story. If the browser keeps WSJ's sign-in out of frames, the page links to wsj.com.
"""

import re
import time
import urllib.parse

from lite.core import NotAnArticle, Site, story
from lite.sites.feeds import feed_items

FEEDS = "https://feeds.content.dowjones.io/public/rss/"
FEED_TTL = 600
PER_SECTION = 20


class Wsj(Site):
    key = "wsj"
    slug = "wsj"
    name = "The Wall Street Journal"
    brand = "WSJ"
    tagline = "Business, markets and world news (opens with your WSJ sign-in)"
    accent = "#0274b6"
    origin = "https://www.wsj.com"
    group = "News"
    feeds = [("World", FEEDS + "RSSWorldNews"), ("U.S. Business", FEEDS + "WSJcomUSBusiness"),
             ("Markets", FEEDS + "RSSMarketsMain"), ("Tech", FEEDS + "RSSWSJD"), ("Opinion", FEEDS + "RSSOpinion")]
    # Stories: /<section>[/<subsection>]/<slug>-<8 hex digits>, or the older /articles/<slug>
    STORY_PATH = re.compile(r"/[a-z-]+(?:/[a-z0-9-]+)*/[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{8}|/articles/[a-z0-9-]+")

    def __init__(self):
        super().__init__()
        self.items = {}       # source path -> the feed item (kept as stories leave the feeds)
        self.loaded = 0

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in ("www.wsj.com", "wsj.com") and self.STORY_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        sections, seen = [], set()
        for name, url in self.feeds:
            stories = []
            for item in feed_items(self.fetcher.get(url, accept="application/rss+xml, application/xml;q=0.9, */*;q=0.8")[1]):
                path = self.read_path(item["link"])
                if not path or path in seen or not item["title"]:
                    continue
                seen.add(path)
                self.items[path] = dict(item, section=name)
                st = story(item["title"], self.local_link(self.origin + path), image=item["image"],
                           summary=item["summary"], published=item["published"], kicker=name)
                st["lead_image"] = item["image"]
                stories.append(st)
            if stories:
                sections.append((name, stories[:PER_SECTION]))
        self.loaded = time.time()
        return {"sections": sections}

    def article(self, path):
        item = self.items.get(path)
        if item is None and time.time() - self.loaded > 60:
            self.front()  # a story from a newer feed than the one last read
            item = self.items.get(path)
        if not self.STORY_PATH.fullmatch(path):
            raise NotAnArticle(path)
        item = item or {}
        return {
            "title": item.get("title") or "The Wall Street Journal",
            "dek": item.get("summary") or "",
            "byline": item.get("author") or "",
            "published": item.get("published"),
            "image": item.get("image") or "",
            "caption": "",
            "body": "",
            "source": self.origin + path,
            "kicker": item.get("section") or "",
            "related": [],
            "embed": self.origin + path,   # shown as wsj.com in a frame (see render_article)
        }
