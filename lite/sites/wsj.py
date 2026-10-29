"""The Wall Street Journal. Its pages turn away automated requests (DataDome), and its device check can't finish
inside a frame, so News Lite never fetches or frames them: the front page comes from WSJ's public RSS feeds, and
a story link opens the story on wsj.com itself (opens_on_site), where the reader is signed in to WSJ as they are.
"""

import re
import urllib.parse

from lite.core import Site, story
from lite.sites.feeds import feed_items

FEEDS = "https://feeds.content.dowjones.io/public/rss/"
PER_SECTION = 20


class Wsj(Site):
    key = "wsj"
    slug = "wsj"
    name = "The Wall Street Journal"
    brand = "WSJ"
    tagline = "Business, markets and world news (stories open on wsj.com)"
    accent = "#0274b6"
    origin = "https://www.wsj.com"
    group = "News"
    opens_on_site = True
    feeds = [("World", FEEDS + "RSSWorldNews"), ("U.S. Business", FEEDS + "WSJcomUSBusiness"),
             ("Markets", FEEDS + "RSSMarketsMain"), ("Tech", FEEDS + "RSSWSJD"), ("Opinion", FEEDS + "RSSOpinion")]
    # Stories: /<section>[/<subsection>]/<slug>-<8 hex digits>, or the older /articles/<slug>
    STORY_PATH = re.compile(r"/[a-z-]+(?:/[a-z0-9-]+)*/[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{8}|/articles/[a-z0-9-]+")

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
                st = story(item["title"], self.local_link(self.origin + path), image=item["image"],
                           summary=item["summary"], published=item["published"], kicker=name)
                st["lead_image"] = item["image"]
                stories.append(st)
            if stories:
                sections.append((name, stories[:PER_SECTION]))
        return {"sections": sections}
