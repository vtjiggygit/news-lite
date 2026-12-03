"""Tom's Hardware, read from its server-rendered pages (#article-body + ld+json). Its reader is shared by the
other Future plc sites (lite/sites/future.py).

Tom's Hardware Premium stories are for paying members, so they aren't shown here: they open as a note with
a link to the original. Deals, "best X" buying guides, coupons and live blogs are kept off the front page.
"""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import (NotAnArticle, NotAvailable, Site, clean_html, img_url, ld_json, link_stories, parse_time,
                       plain_text, story)

ORIGIN = "https://www.tomshardware.com"
# Articles: /<section>[/<subsection>...]/<slug of five or more words>
ARTICLE_PATH = re.compile(r"/(?!live/|coupons|premium|membership)[a-z0-9-]+(?:/[a-z0-9-]+)*/[a-z0-9]+(?:-[a-z0-9]+){4,}")
OFF_FRONT = re.compile(r"(?:^|[/-])(?:deals?|sale|best|cheapest|coupons?|discount|prime-day|big-deal|price-drop|usd\d+-off)(?:[/-]|$)")
# Future plc's deal ("hawk") widgets, product boxes, newsletter forms, video players and membership prompts.
# (Story text itself sits in "kiosq"/"see-more" wrappers, and data tables in "slice-container" ones.)
BODY_DROP = ["[class*=hawk-widget]", "[class*=hawk-deal]", "[class*=newsletter]", "[class*=jwplayer]",
             "[class*=product-]", "[class*=deal-]", "[class*=inline-cta]", "[class*=fancy-box]", "[class*=membership]",
             ".van_vid_carousel", "[class*=vanilla-video]", ".see-more__filter",
             ".subcontainer", "[class*=tooltip]",  # the "Follow us / add us as a preferred source" bar
             "#section-read-more", "#section-read-more + ul",  # Kiplinger's closing "Read More" list
             "[id^=blueconic]", "[class*=blueconic]"]  # newsletter / free-issue promo boxes
JUNK = re.compile(r"(?i)^(?:get tom's hardware's best news|follow tom's hardware on google news|"
                  r"sign up to get the best content|join (?:our|the) .*newsletter|be sure to click the follow button)")
SECTIONS = {"pc-components": "PC components", "tech-industry": "Tech industry", "software": "Software",
            "desktops": "Desktops", "laptops": "Laptops", "peripherals": "Peripherals", "news": "News",
            "video-games": "Video games", "monitors": "Monitors", "networking": "Networking", "3d-printing": "3D printing",
            "maker-stem": "Maker", "raspberry-pi": "Raspberry Pi", "phones": "Phones", "service-providers": "Internet"}


class FuturePlc(Site):
    """A Future plc site (Tom's Hardware, Space.com, Live Science, Kiplinger): the same page template, so the
    same reader. Subclasses set the origin, the article path pattern and what's kept off the front page."""
    article_path = ARTICLE_PATH
    off_front = OFF_FRONT
    sections = {}
    junk = JUNK

    @property
    def hosts(self):
        host = urllib.parse.urlsplit(self.origin).netloc
        return {host, host.removeprefix("www.")}

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in self.hosts and self.article_path.fullmatch(parts.path):
            return parts.path
        return None

    def section_of(self, path):
        """The story's section, from its first path segment: named in `sections`, else that segment in title
        case ("planet-earth" -> "Planet Earth"). Old-style paths (/12345-slug.html) have no section."""
        segments = path.strip("/").split("/")
        first = segments[0]
        if self.sections:
            return self.sections.get(first, "")
        if len(segments) < 2 or first[:1].isdigit():
            return ""
        return " ".join(w.capitalize() for w in first.split("-"))

    def cards(self, soup):
        """Stories from the homepage's listing cards (a.article-link, or a.wdn-listv2-item-link in the newer
        template): the headline is the card's aria-label or title element, not its whole text, which also holds
        the byline and the summary."""
        stories, seen = [], {}
        for a in soup.select("a.article-link[href], a.wdn-listv2-item-link[href]"):
            link = self.local_link(a["href"])
            # The headline element, not the topic label beside it ("wdn-listv2-item-content-title-label").
            title = a.get("aria-label") or a.select_one(".article-name, .wdn-listv2-item-content-title")
            title = title if isinstance(title, str) else (title.get_text(" ", strip=True) if title else "")
            label = a.select_one(".wdn-listv2-item-content-title-label, .category-link")
            label = label.get_text(" ", strip=True) if label else ""
            label = label[:1].upper() + label[1:]  # some labels are lowercase ("savings")
            if link in seen:  # the same story in another block, perhaps with its topic label this time
                seen[link]["kicker"] = seen[link]["kicker"] or label
                continue
            if not link or len(title) < 15:
                continue
            figure = a.select_one("[data-original]")
            image = figure["data-original"] if figure else img_url(a.find("img"), 400, self.origin)
            synopsis, when = a.select_one(".synopsis, [class*=item-content-strapline]"), a.find("time")
            st = story(title, link, image=image, summary=synopsis.get_text(" ", strip=True) if synopsis else "",
                       published=parse_time(when.get("datetime")) if when else None, kicker=label)
            st["lead_image"] = image
            seen[link] = st
            stories.append(st)
        return stories

    @property
    def paid(self):
        """Links found to be Premium stories."""
        return self.__dict__.setdefault("_paid", set())

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(self.origin + "/")[1], "lxml")
        skip = soup.find_all(["nav", "footer"]) + soup.select("header.header, #main-nav, [class*=menu]")
        stories = self.cards(soup)
        if len(stories) < 8:  # a homepage without the usual cards
            stories = link_stories(soup.body or soup, self.local_link, skip=skip, base=self.origin)
        stories = [st for st in stories if not self.off_front.search(st["link"].split("/read", 1)[1])
                   and st["link"] not in self.paid]
        for st in stories:  # the card's topic label, else the section in the address
            st["kicker"] = st.get("kicker") or self.section_of(st["link"].split("/read", 1)[1])
        return {"sections": [(n, s) for n, s in (("Latest", stories[:25]), ("More stories", stories[25:])) if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        if re.search(r"isPremium\s*=\s*true", page):
            self.paid.add(self.local_link(self.origin + path))  # kept off the front page from now on
            raise NotAvailable(f"This is a {self.name} Premium story, for paying members, so it opens on {self.name}.")
        soup = BeautifulSoup(page, "lxml")
        # Reviews describe the product instead of the article, so fall back to the page's meta tags.
        ld = ld_json(soup, {"NewsArticle", "Article", "Review", "BlogPosting", "TechArticle"})
        meta = {(m.get("property") or m.get("name")): m.get("content") for m in soup.find_all("meta")}
        body = soup.select_one("#article-body")
        if body is None or len(body.get_text(strip=True)) < 200:
            raise NotAnArticle(path)  # live blogs, galleries, hub pages
        body.attrs = {}  # its "paywall-locker" class (on every story; Premium ones were turned away above)
        #                  would make the cleaner drop the whole body as paywall furniture
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image") or meta.get("og:image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        byline = ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name"))
        return {
            "title": plain_text(ld.get("headline") or meta.get("og:title")) or plain_text(str(soup.find("h1") or "")),
            "dek": plain_text(ld.get("description") or meta.get("description")),
            "byline": byline or plain_text(meta.get("author")),
            "published": parse_time(ld.get("datePublished") or meta.get("article:published_time")),
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": clean_html(body, self.origin, self.local_link, drop=BODY_DROP, junk_text=self.junk),
            "source": final_url,
            "kicker": self.section_of(path),
            "related": [],
        }


class TomsHardware(FuturePlc):
    key = "tomshardware"
    slug = "tomshardware"
    name = "Tom's Hardware"
    brand = "Tom's Hardware"
    tagline = "PC hardware news and reviews"
    accent = "#c41e3a"
    origin = ORIGIN
    group = "Tech"
    sections = SECTIONS
