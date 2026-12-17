"""Outlets whose front page comes from their RSS/Atom feeds and whose articles are read from their pages:
NPR (its text-only site, text.npr.org), CBS News, NBC News and The Register."""

import re
import urllib.parse
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, link_stories, parse_time, plain_text, story
from lite.sites.feeds import feed_items, get_page

ARTICLE_TYPES = {"NewsArticle", "Article", "ReportageNewsArticle", "AnalysisNewsArticle", "BlogPosting"}


def ld_people(ld):
    authors = ld.get("author") or []
    authors = [authors] if isinstance(authors, dict) else authors
    return ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name"))


def ld_picture(ld):
    image = ld.get("image")
    image = image[0] if isinstance(image, list) and image else image
    image = image.get("url") if isinstance(image, dict) else image
    return image if isinstance(image, str) and image.startswith("https://") else ""


def npr_time(text):
    """ "Thursday, October 22, 2026 • 5:00 AM EDT" -> an aware datetime (NPR gives US Eastern time)."""
    m = re.search(r"(\w+ \d{1,2}, \d{4})\s*•\s*(\d{1,2}:\d\d [AP]M) (E[DS]T)", text or "")
    if not m:
        return None
    try:
        local = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%B %d, %Y %I:%M %p")
    except ValueError:
        return None
    return local.replace(tzinfo=timezone(timedelta(hours=-4 if m.group(3) == "EDT" else -5)))


class FeedFront(Site):
    """Front page from `feeds` [(section name, feed URL)]; articles are paths matching `article_path`."""
    feeds = []
    article_path = re.compile(r"/.+")
    body_selector = ""      # CSS selector of the article's text blocks
    body_drop = ()
    junk_text = None

    @property
    def hosts(self):
        host = urllib.parse.urlsplit(self.origin).netloc
        return {host, host.removeprefix("www."), "www." + host.removeprefix("www.")}

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in self.hosts and self.article_path.fullmatch(parts.path):
            return parts.path
        return None

    @property
    def listed(self):
        """Our link -> the feed item it came from, for blocked_summary()."""
        return self.__dict__.setdefault("_listed", {})

    def front(self):
        sections, seen, failed = [], set(), None
        for name, url in self.feeds:
            stories = []
            try:  # one broken feed (Business Standard's Markets, 2026-12-16) mustn't take down the others
                items = feed_items(self.fetcher.get(url, accept="application/rss+xml, application/atom+xml, */*")[1])
            except Exception as e:
                failed = failed or e
                continue
            for item in items:
                link = self.local_link(item["link"])
                if not link or link in seen or not item["title"] or item.get("premium"):
                    continue  # (a subscriber story can't be read here)
                seen.add(link)
                self.listed[link] = item
                st = story(item["title"], link, image=item["image"], summary=item["summary"],
                           published=item["published"], kicker=(item["categories"] or [""])[0])
                st["lead_image"] = item["image"]
                stories.append(st)
            if stories:
                sections.append((name, stories))
        if failed and not sections:
            raise failed
        return {"sections": sections}

    def article(self, path):
        final_url, page = get_page(self, path, self.listed)
        if final_url is None:
            return page  # the outlet blocks us: its feed's summary
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, ARTICLE_TYPES)
        blocks = soup.select(self.body_selector)
        body = "".join(clean_html(b, self.origin, self.local_link, drop=self.body_drop, junk_text=self.junk_text)
                       for b in blocks)
        if len(plain_text(body)) < 200:
            raise NotAnArticle(path)  # live blogs, videos, galleries
        meta = {(m.get("property") or m.get("name") or "").lower(): m.get("content") for m in soup.find_all("meta")}
        section = ld.get("articleSection")
        return {
            "title": plain_text(ld.get("headline") or meta.get("og:title")) or plain_text(str(soup.find("h1") or "")),
            "dek": plain_text(ld.get("description") or meta.get("og:description")),
            "byline": ld_people(ld) or plain_text(meta.get("author")),
            "published": parse_time(ld.get("datePublished") or meta.get("article:published_time")),
            "image": ld_picture(ld) or (meta.get("og:image") or ""),
            "caption": "",
            "body": body,
            "source": final_url,
            "kicker": plain_text(section[0] if isinstance(section, list) and section else section),
            "related": [],
        }


class Npr(FeedFront):
    """Stories are read from text.npr.org, NPR's own text-only site; the front page and pictures come from its
    RSS feeds (links there go to www.npr.org/<date>/<id>/<slug>; the story id is the same)."""
    key = "npr"
    slug = "npr"
    name = "NPR"
    brand = "NPR"
    tagline = "National Public Radio news"
    accent = "#1a5aa6"
    origin = "https://text.npr.org"
    group = "News"
    feeds = [("News", "https://feeds.npr.org/1001/rss.xml"), ("World", "https://feeds.npr.org/1004/rss.xml"),
             ("Science", "https://feeds.npr.org/1007/rss.xml")]
    STORY_ID = re.compile(r"(?:nx|g)-s\d-\d+|\d{8,}")
    pictures = {}  # story id -> picture from the feed (the text-only site has none)

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc not in ("text.npr.org", "www.npr.org", "npr.org"):
            return None
        segments = [s for s in parts.path.split("/") if s]
        if len(segments) == 1 and self.STORY_ID.fullmatch(segments[0]):  # text.npr.org/<id>, www.npr.org/<id>
            return "/" + segments[0]
        if len(segments) >= 4 and re.fullmatch(r"\d{4}", segments[0]) and self.STORY_ID.fullmatch(segments[3]):
            return "/" + segments[3]
        return None

    def original(self, source_path):
        return "https://www.npr.org" + source_path

    def front(self):
        front = super().front()
        for _, stories in front["sections"]:
            for st in stories:
                if st["image"]:
                    self.pictures[st["link"].rsplit("/", 1)[-1]] = st["image"]
        return front

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        soup = BeautifulSoup(page, "lxml")
        head, body = soup.select_one(".story-head"), soup.select_one(".paragraphs-container")
        if head is None or body is None:
            raise NotAnArticle(path)
        lines = [p.get_text(" ", strip=True) for p in head.find_all("p")]
        byline = next((x.removeprefix("By ") for x in lines if x.startswith("By ")), "")
        when = next((x for x in lines if "•" in x), "")
        crumbs = soup.select(".slug-line a")
        return {
            "title": plain_text(head.find("h1").get_text(" ", strip=True)) if head.find("h1") else "",
            "dek": "",
            "byline": byline,
            "published": npr_time(when),
            "image": self.pictures.get(path.strip("/"), ""),
            "caption": "",
            "body": clean_html(body, "https://www.npr.org", self.local_link, drop=["img[src*=tracking]"]),
            "source": self.original(path),
            "kicker": crumbs[-1].get_text(strip=True) if len(crumbs) > 1 else "",
            "related": [],
        }


class CbsNews(FeedFront):
    key = "cbsnews"
    slug = "cbsnews"
    name = "CBS News"
    brand = "CBS News"
    tagline = "U.S. and world news"
    accent = "#0b2a4a"
    origin = "https://www.cbsnews.com"
    group = "News"
    feeds = [("Latest", "https://www.cbsnews.com/latest/rss/main"), ("U.S.", "https://www.cbsnews.com/latest/rss/us"),
             ("World", "https://www.cbsnews.com/latest/rss/world")]
    # Stories: /news/<slug>/ (and local stations' /<city>/news/<slug>/)
    article_path = re.compile(r"(?:/[a-z]+)?/news/[a-z0-9]+(?:-[a-z0-9]+)+/?")
    body_selector = "section.content__body"
    body_drop = ["[class*=embed]", "[class*=related]", "[class*=newsletter]", "figure.embed--type-video"]
    junk_text = re.compile(r"(?i)^(?:more from cbs news|watch cbs news|download the free cbs news app)")

    def front(self):
        # The homepage has full-size pictures (the feeds only 60px thumbnails); the feeds supply the times.
        soup = BeautifulSoup(self.fetcher.get(self.origin + "/")[1], "lxml")
        stories = link_stories(soup.body or soup, self.local_link, skip=soup.find_all(["nav", "footer", "header"]),
                               base=self.origin)
        try:
            dated = {st["link"]: st for _, sts in super().front()["sections"] for st in sts}
        except Exception:
            dated = {}
        for st in stories:
            known = dated.pop(st["link"], None)
            st["published"] = known["published"] if known else None
            st["summary"] = st["summary"] or (known["summary"] if known else "")
            st["lead_image"] = st["image"]
        more = [dict(st, image="", lead_image="") for st in dated.values()]  # feed-only stories, without thumbnails
        return {"sections": [(n, s) for n, s in (("Top stories", stories), ("More news", more)) if s]}


class NbcNews(FeedFront):
    key = "nbcnews"
    slug = "nbcnews"
    name = "NBC News"
    brand = "NBC News"
    tagline = "U.S. and world news"
    accent = "#2a4ea0"
    origin = "https://www.nbcnews.com"
    group = "News"
    feeds = [("Top stories", "https://feeds.nbcnews.com/nbcnews/public/news")]
    # Stories: /<section>[/<subsection>]/<slug>-rcna<id>; live blogs and videos have other shapes
    article_path = re.compile(r"/(?!video/|select/)[a-z0-9-]+(?:/(?!live-blog)[a-z0-9-]+)*/[a-z0-9-]+-rcna\d+")
    body_selector = "div.article-body__content"
    # "For Subscribers" link carousels ("bacon" packages) sit between paragraphs.
    body_drop = ["[class*=recommended]", "[class*=related]", "[class*=newsletter]", "[class*=ad-container]",
                 "[data-testid=subscriber-recirc]", "[class*=subscriberRecirc]", "[class*=baconPackage]",
                 "[data-testid=baconPackage]"]
    junk_text = re.compile(r"(?i)^(?:sign up for|download the nbc news app|follow nbc news|"
                           r"and if you.re a fan, please share)")


class TheRegister(FeedFront):
    key = "theregister"
    slug = "theregister"
    name = "The Register"
    brand = "The Register"
    tagline = "Biting the hand that feeds IT"
    accent = "#b20000"
    origin = "https://www.theregister.com"
    group = "Tech"
    feeds = [("Latest", "https://www.theregister.com/headlines.atom")]
    # Stories: /<section>/<yyyy>/<mm>/<dd>/<slug>/<id>
    article_path = re.compile(r"/[a-z_-]+/\d{4}/\d\d/\d\d/[a-z0-9_-]+(?:/\d+)?/?")
    body_selector = "#body"
    body_drop = ["[class*=listinks]", "[class*=wptl]", "[class*=newsletter]", ".adun", "[class*=related]"]
    junk_text = re.compile(r"(?i)^(?:get our tech resources|sponsored:|bootnote)")

    def article(self, path):
        a = None
        try:
            a = super().article(path)
        except NotAnArticle:
            pass
        if a is None:
            # The newer template has no #body: its text sits in "bodytext" blocks.
            self.body_selector, saved = "div.bodytext, div.text-container", self.body_selector
            try:
                a = super().article(path)
            finally:
                self.body_selector = saved
        return a
