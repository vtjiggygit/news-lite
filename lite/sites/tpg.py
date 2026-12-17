"""The Points Guy, read from its server-rendered pages (since its October 2026 redesign the pages no longer
embed Next.js page data).

The front page is the homepage's story cards, with times and sections from the RSS feed (the 20 newest stories,
in full). An article is the page's editorial body (`article[class*=editorial-body]`) with the page's schema.org
data; its ad slots and card-offer boxes are left out, and pictures come from TPG's image CDN at a phone-friendly
size. If a page ever comes without that body, a story still in the feed is shown from the feed's text.
"""

import re
import time
import urllib.parse
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, link_stories, parse_time, plain_text, story
from lite.sites.feeds import NS, feed_items

ORIGIN = "https://thepointsguy.com"
FEED_URL = ORIGIN + "/feed/"
FEED_TTL = 600
ARTICLE_PATH = re.compile(r"(?:/[a-z0-9-]+){1,3}/?")
# Credit-card review pages are affiliate product pages (and a different page type), not articles.
NOT_ARTICLE_PREFIXES = ("/credit-cards/reviews/",)
NOT_ARTICLE = {"lp", "oc", "apply", "author", "tag", "category", "topic", "search", "newsletters", "about", "privacy-policy",
               "terms-of-use", "contact", "careers", "points-valuations", "card-offers"}
# Ad slots ("lg:hidden" boxes that say "Advertisement"), card-offer boxes (asides, dropped anyway) and CTAs.
BODY_DROP = ['[class~="lg:hidden"]', "[class*=card-offer]", "[class*=cta]", "[class*=newsletter]"]
# Disclaimers and plugs TPG adds around card mentions.
JUNK = re.compile(r"(?i)^(?:for rates and fees (?:on|of) |the information for .{0,120} has been collected independently|"
                  r"editorial disclaimer|opinions expressed here|this post contains references to products|"
                  r"editor'?s note: this is a recurring post|related:|daily newsletter|sign up for|"
                  r"enrollment (?:is )?required|advertisement$)")
RELATED_LIMIT = 8


def section_of(path):
    """ "/credit-cards/…" -> "Credit cards" (the feed has no categories)."""
    first = path.strip("/").split("/")[0]
    return first.replace("-", " ").capitalize() if first else ""


def resized(src, width):
    """TPG's image CDN resizes on request; the originals are ~2400px."""
    base = src.split("?")[0] if src else ""
    # A bare "/_next/image" has no picture in it (the homepage gives one for its card-offer hub pages)
    return f"{base}?width={width}" if base and not base.endswith("/_next/image") else ""


class PointsGuy(Site):
    key = "tpg"
    slug = "tpg"
    tagline = "Points, miles and travel deals"
    name = "The Points Guy"
    brand = "TPG"
    accent = "#1a56c4"
    origin = ORIGIN
    group = "Points & travel"

    def __init__(self):
        super().__init__()
        self.posts = {}       # source path -> the feed item (with its full text), kept as stories leave the feed
        self.feed_loaded = 0
        self.unreadable = set()  # our links found not to be articles (the 2027 trends report microsite): kept off
                                 # the front and skipped by Next from then on

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        segments = [s for s in parts.path.split("/") if s]
        # Articles have multi-word slugs; one-word slugs are topic hubs (/cruise/norwegian/). Card reviews
        # ("/credit-cards/…-card-review/") are affiliate product pages, and two-word /cruise/ slugs are
        # cruise-line hubs (/cruise/paul-gauguin/). Other product pages look like articles and get the
        # reader's "topic or product page" notice instead.
        slug = segments[-1] if segments else ""
        if ("-" not in slug or (segments[0] == "credit-cards" and slug.endswith("-review"))
                or (segments[0] == "cruise" and slug.count("-") < 2)):
            return None
        if (parts.netloc in ("thepointsguy.com", "www.thepointsguy.com") and ARTICLE_PATH.fullmatch(parts.path)
                and len(segments) >= 2 and segments[0] not in NOT_ARTICLE and len(segments[-1]) >= 6
                and not parts.path.startswith(NOT_ARTICLE_PREFIXES)):
            return parts.path.rstrip("/")  # one address per story (the homepage and the feed differ)
        return None

    @staticmethod
    def key_of(path):
        return path.rstrip("/")

    def feed(self):
        """{path without trailing slash: item}: the RSS feed's stories, reloaded at most every FEED_TTL seconds."""
        if time.time() - self.feed_loaded < FEED_TTL and self.posts:
            return self.posts
        xml = self.fetcher.get(FEED_URL, accept="application/rss+xml, application/xml;q=0.9, */*;q=0.8")[1]
        texts = {(i.findtext("link") or "").strip(): i.findtext("content:encoded", namespaces=NS) or ""
                 for i in ET.fromstring(xml.encode("utf-8")).iter("item")}
        for item in feed_items(xml):
            path = self.read_path(item["link"])
            if path:
                self.posts[self.key_of(path)] = dict(item, content=texts.get(item["link"], ""), path=path)
        self.feed_loaded = time.time()
        return self.posts

    def feed_story(self, item):
        st = story(item["title"], self.local_link(ORIGIN + item["path"]), image=resized(item["image"], 300),
                   summary=item["summary"], published=item["published"],
                   kicker=(item["categories"] or [""])[0] or section_of(item["path"]))
        st["lead_image"] = resized(item["image"], 900)
        return st

    # -- front page
    def front(self):
        soup = BeautifulSoup(self.fetcher.get(ORIGIN + "/")[1], "lxml")
        stories = link_stories(soup.body or soup, self.local_link, skip=soup.find_all(["nav", "footer", "header"]),
                               base=ORIGIN)
        stories = [st for st in stories if st["link"] not in self.unreadable]
        try:
            feed = self.feed()
        except Exception:
            feed = {}  # the homepage alone is enough
        shown = set()
        for st in stories:
            item = feed.get(self.key_of(st["link"].split("/read", 1)[1]))
            st["lead_image"] = resized(st["image"], 900)
            st["image"] = resized(st["image"], 300)
            if item:
                st["published"] = st["published"] or item["published"]
                st["summary"] = st["summary"] or item["summary"]
            st["kicker"] = st["kicker"] or section_of(st["link"].split("/read", 1)[1])
            shown.add(st["link"])
        newest = sorted((i for i in feed.values() if i.get("published")), key=lambda i: i["published"], reverse=True)
        latest = [self.feed_story(i) for i in newest[:20]]
        latest = [st for st in latest if st["link"] not in shown]
        sections = [("Top stories", stories[:20]), ("Latest", latest), ("More stories", stories[20:])]
        return {"sections": [(name, sts) for name, sts in sections if sts]}

    # -- article page
    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article", "BlogPosting", "Review"})
        body = soup.select_one("article[class*=editorial-body]")
        item = None
        if body is None or len(body.get_text(strip=True)) < 200:
            item = self.feed().get(self.key_of(path))
            if not item or not item.get("content"):
                self.unreadable.add(self.local_link(ORIGIN + path))
                raise NotAnArticle(path)
            body = BeautifulSoup(item["content"], "lxml").body
        for img in body.find_all("img"):
            if "runway-media" in (img.get("src") or ""):
                img["src"] = resized(img["src"], 900)
            img.attrs.pop("srcset", None)
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        section = ld.get("articleSection")
        return {
            "title": plain_text(ld.get("headline")) or (item or {}).get("title") or plain_text(str(soup.find("h1") or "")),
            "dek": plain_text(ld.get("description")),
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name"))
                      or (item or {}).get("author", ""),
            "published": parse_time(ld.get("datePublished")) or (item or {}).get("published"),
            "image": resized(image, 900) if isinstance(image, str) and image.startswith("https://")
                     else resized((item or {}).get("image", ""), 900),
            "caption": "",
            "body": clean_html(body, ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK),
            "source": final_url,
            "kicker": plain_text(section[0] if isinstance(section, list) and section else section)
                      or ((item or {}).get("categories") or [""])[0],
            "related": self.related(path),
        }

    def related(self, path):
        """The newest other stories from the feed."""
        try:
            feed = self.feed()
        except Exception:
            return []
        here = self.key_of(path)
        newest = sorted((i for k, i in feed.items() if k != here and i.get("published")),
                        key=lambda i: i["published"], reverse=True)
        stories = [self.feed_story(i) for i in newest[:RELATED_LIMIT]]
        return [("Latest from The Points Guy", stories)] if stories else []
