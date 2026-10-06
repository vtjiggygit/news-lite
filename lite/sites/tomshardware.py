"""Tom's Hardware, read from its server-rendered pages (#article-body + ld+json).

Tom's Hardware Premium stories are for paying members, so they aren't shown here: they open as a note with
a link to the original. Deals, "best X" buying guides, coupons and live blogs are kept off the front page.
"""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, NotAvailable, Site, clean_html, ld_json, link_stories, parse_time, plain_text

ORIGIN = "https://www.tomshardware.com"
# Articles: /<section>[/<subsection>...]/<slug of five or more words>
ARTICLE_PATH = re.compile(r"/(?!live/|coupons|premium|membership)[a-z0-9-]+(?:/[a-z0-9-]+)*/[a-z0-9]+(?:-[a-z0-9]+){4,}")
OFF_FRONT = re.compile(r"(?:^|[/-])(?:deals?|sale|best|cheapest|coupons?|discount|prime-day|big-deal|price-drop|usd\d+-off)(?:[/-]|$)")
# Future plc's deal ("hawk") widgets, product boxes, newsletter forms, video players and membership prompts.
# (Story text itself sits in "kiosq"/"see-more" wrappers, and data tables in "slice-container" ones.)
BODY_DROP = ["[class*=hawk-widget]", "[class*=hawk-deal]", "[class*=newsletter]", "[class*=jwplayer]",
             "[class*=product-]", "[class*=deal-]", "[class*=inline-cta]", "[class*=fancy-box]", "[class*=membership]",
             ".van_vid_carousel", "[class*=vanilla-video]", ".see-more__filter",
             ".subcontainer", "[class*=tooltip]"]  # the "Follow us / add us as a preferred source" bar
JUNK = re.compile(r"(?i)^(?:get tom's hardware's best news|follow tom's hardware on google news|"
                  r"sign up to get the best content|join (?:our|the) .*newsletter|be sure to click the follow button)")
SECTIONS = {"pc-components": "PC components", "tech-industry": "Tech industry", "software": "Software",
            "desktops": "Desktops", "laptops": "Laptops", "peripherals": "Peripherals", "news": "News",
            "video-games": "Video games", "monitors": "Monitors", "networking": "Networking", "3d-printing": "3D printing",
            "maker-stem": "Maker", "raspberry-pi": "Raspberry Pi", "phones": "Phones", "service-providers": "Internet"}


def section_of(path):
    return SECTIONS.get(path.strip("/").split("/")[0], "")


class TomsHardware(Site):
    key = "tomshardware"
    slug = "tomshardware"
    name = "Tom's Hardware"
    brand = "Tom's Hardware"
    tagline = "PC hardware news and reviews"
    accent = "#c41e3a"
    origin = ORIGIN
    group = "Tech"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc in ("www.tomshardware.com", "tomshardware.com") and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(ORIGIN + "/")[1], "lxml")
        skip = soup.find_all(["nav", "footer"]) + soup.select("header.header, #main-nav, [class*=menu]")
        stories = [st for st in link_stories(soup.body or soup, self.local_link, skip=skip, base=ORIGIN)
                   if not OFF_FRONT.search(st["link"].split("/read", 1)[1])]
        for st in stories:
            st["kicker"] = section_of(st["link"].split("/read", 1)[1])
        return {"sections": [(n, s) for n, s in (("Latest", stories[:25]), ("More stories", stories[25:])) if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        if re.search(r"isPremium\s*=\s*true", page):
            raise NotAvailable("This is a Tom's Hardware Premium story, for paying members, so it opens on "
                               "Tom's Hardware.")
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
            "body": clean_html(body, ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK),
            "source": final_url,
            "kicker": section_of(path),
            "related": [],
        }
