"""NDTV, read from its server-rendered pages. Recommendations are the "Related Stories" box under each
article. Videos and the sports site (sports.ndtv.com) link to the original.

NDTV's Akamai CDN sometimes answers this server's IP with 403 "Access Denied" (seen 2026-10-28 and 2026-12-02).
Then the front comes from NDTV's openly served top-stories feed, and articles show that feed's summary."""

import re
import urllib.error
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, link_stories, parse_time, plain_text, story
from lite.sites.feeds import BLOCKED, feed_items, get_page

ORIGIN = "https://www.ndtv.com"
FEED = "https://feeds.feedburner.com/ndtvnews-top-stories"
# Articles: /<section>[/<subsection>]/<slug>-<numeric id>
ARTICLE_PATH = re.compile(r"/(?!video/|videos/|webstories/|photos/)[a-z-]+(?:/[a-z-]+)?/[a-z0-9-]+-\d{6,}")
BODY_DROP = ["[class*=RelTag]", "[class*=taboola]", "[class*=AdArSld]", "[class*=also-read]", "[class*=alsoread]",
             "[class*=vjs]", "[class*=embed-video]"]
JUNK = re.compile(r"(?i)^(?:also read|(?:\(?)(?:with inputs from|this story has not been edited)|track latest news live|got a follow.up question)")
# Where the story text sits in NDTV's templates (news, features/health, opinion), most common first.
BODY_SELECTORS = ["div.Art-exp_wr", "div.Art-exp_cn", "[itemprop=articleBody]", "div.StpMl_txt-wr"]
RELATED_LIMIT = 8


CONTENT_TAGS = ["p", "h2", "h3", "blockquote", "figure", "table", "ul", "ol", "img"]
MENU_CLASS = re.compile(r"^(?:dd-nav|pst-by|Pst_|PblsAut|SSR_)")
# NDTV's AI summary box ("ASum") and the questions it suggests asking its AI assistant
WIDGET_CLASS = re.compile(r"^ASum")
ASK_LINK = re.compile(r"ndtv\.com/ask")


def story_parts(body):
    """The body's text, headings, lists and pictures, without the author menu around them. Opinion pages
    leave that menu's list items unclosed, so the parser nests the whole column inside the menu."""
    parts = []
    for el in body.find_all(CONTENT_TAGS):
        inside = [el] if el.name != "img" else [el, *el.parents]  # author photos sit deep in the menu
        if any(MENU_CLASS.match(c) for x in inside for c in x.get("class") or []):
            continue
        if el.get("id") == "story_image_main":
            continue  # the lead photo, already shown above the body
        if any(p in parts for p in el.parents):
            continue  # already inside a part we keep
        if any(WIDGET_CLASS.match(c) for x in el.parents for c in x.get("class") or []):
            continue
        if el.find("a", href=ASK_LINK) or (el.name in ("ul", "ol") and el.find(class_=MENU_CLASS)):
            continue
        parts.append(el)
    return "".join(str(el) for el in parts)


def text(value):
    """NDTV's structured data is HTML-escaped twice ("J&amp;amp;K")."""
    return plain_text(plain_text(value))


class Ndtv(Site):
    key = "ndtv"
    slug = "ndtv"
    name = "NDTV"
    brand = "NDTV"
    tagline = "India and world news"
    accent = "#d0021b"
    origin = ORIGIN
    group = "News"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc in ("www.ndtv.com", "ndtv.com") and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    @property
    def listed(self):
        """Our link -> its item in the top-stories feed (when the front came from it), for the summary fallback."""
        return self.__dict__.setdefault("_listed", {})

    def front(self):
        try:
            page = self.fetcher.get(ORIGIN + "/")[1]
        except urllib.error.HTTPError as exc:
            if exc.code not in BLOCKED:
                raise
            return self.feed_front()
        soup = BeautifulSoup(page, "lxml")
        skip = soup.find_all(["header", "nav", "footer"])
        stories = link_stories(soup.body or soup, self.local_link, skip=skip)
        for st in stories:
            st["kicker"] = st["link"].split("/read/", 1)[1].split("/")[0].replace("-news", "").replace("-", " ").title()
        return {"sections": [("Top stories", stories[:20]), ("More news", stories[20:80])]}

    def feed_front(self):
        stories = []
        for item in feed_items(self.fetcher.get(FEED, accept="application/rss+xml, */*")[1]):
            link = self.local_link(item["link"])
            if not link or not item["title"] or any(st["link"] == link for st in stories):
                continue
            self.listed[link] = item
            st = story(item["title"], link, image=item["image"], summary=item["summary"], published=item["published"],
                       kicker=link.split("/read/", 1)[1].split("/")[0].replace("-news", "").replace("-", " ").title())
            st["lead_image"] = item["image"]
            stories.append(st)
        return {"sections": [("Top stories", stories[:20]), ("More news", stories[20:80])]}

    def article(self, path):
        final_url, page = get_page(self, path, self.listed)
        if final_url is None:
            return page  # NDTV blocks us: the feed's summary
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article"})
        body = None
        for selector in BODY_SELECTORS:  # opinion pages split into several blocks; the text is the longest
            body = max(soup.select(selector), key=lambda el: len(el.get_text(strip=True)), default=None)
            if body is not None and len(body.get_text(strip=True)) >= 200:
                break
            body = None
        if not ld or body is None:
            raise NotAnArticle(path)  # videos, live blogs, photo galleries
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        return {
            "title": text(ld.get("headline")),
            "dek": text(ld.get("description")),
            "byline": ", ".join(text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")),
            "published": parse_time(ld.get("datePublished")),
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": clean_html(story_parts(body), ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK),
            "source": final_url.split("?")[0],
            "kicker": text(ld.get("articleSection")),
            "related": self.related(soup, path),
        }

    def related(self, soup, path):
        box = soup.select_one("div.RelTag_Crd-wr")
        if not box:
            return []
        here = self.local_link(ORIGIN + path)
        stories = [st for st in link_stories(box, self.local_link, min_title=15) if st["link"] != here]
        return [("Related Stories", stories[:RELATED_LIMIT])] if stories else []
