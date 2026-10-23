"""Valnet sites (XDA Developers, Android Police), which share one publishing system. They're read from
their server-rendered pages; recommendations come from the "Recommended" block under each article."""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, parse_time, plain_text, srcset_pick, story

# Articles live at /<multi-word-slug>/; tags, categories and site pages have other shapes.
ARTICLE_PATH = re.compile(r"/[a-z0-9]+(?:-[a-z0-9]+){3,}/?")
# Deal posts are readable but kept off the front page, like CNET's.
DEAL_PATH = re.compile(r"(?:^|[/-])deals?(?:[/-]|$)")
# In-body story cards, galleries' controls, product/deal widgets and newsletter boxes.
BODY_DROP = ["[class*=display-card]", "[class*=product]", "[class*=deal]", "[class*=affiliate]",
             "[class*=newsletter]", "[class*=gallery-controls]"]
# Newsletter pitches written as ordinary paragraphs.
JUNK = re.compile(r"(?i)newsletter preferences|^want to stay in the loop")
RELATED_LIMIT = 8


def card_image(card, width=300):
    img = card.find("img")
    if not img:
        return ""
    return (img.get("data-img-url") or srcset_pick(img.get("srcset"), width) or img.get("src") or "").strip()


class Valnet(Site):
    @property
    def hosts(self):
        host = urllib.parse.urlsplit(self.origin).netloc
        return {host, host.removeprefix("www.")}

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in self.hosts and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def cards(self, cards, seen, skip_deals=False):
        stories = []
        for card in cards:
            link_el = card.select_one(".display-card-title a")
            link = self.local_link(link_el.get("href")) if link_el else None
            if not link or link in seen or (skip_deals and DEAL_PATH.search(link)):
                continue
            seen.add(link)
            kicker = card.select_one(".dc-tag-label")
            summary = card.select_one(".display-card-excerpt")
            time_el = card.find("time")
            st = story(link_el.get_text(" ", strip=True), link, image=card_image(card),
                       summary=summary.get_text(" ", strip=True) if summary else "",
                       published=parse_time(time_el.get("datetime")) if time_el else None,
                       kicker=kicker.get_text(" ", strip=True) if kicker else "")
            st["lead_image"] = card_image(card, 800)
            stories.append(st)
        return stories

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(self.origin + "/")[1], "lxml")
        cards = soup.select(".display-card")
        seen = set()
        top = self.cards([c for c in cards if "home-latest" not in (c.get("class") or [])], seen, True)
        latest = self.cards([c for c in cards if "home-latest" in (c.get("class") or [])], seen, True)
        return {"sections": [(n, s) for n, s in (("Latest", top), ("More stories", latest)) if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article", "BlogPosting", "Review", "TechArticle"})
        content = soup.select_one("#article-body")
        if not ld or content is None or len(content.get_text(strip=True)) < 200:
            raise NotAnArticle(path)
        # In-text links to the site's own pages sit in "display-card-hyperlink" spans; keep their words (only
        # the story cards are dropped).
        for span in content.select("[class*=display-card-hyperlink]"):
            for icon in span.find_all("img"):  # the linked page's 22px logo
                icon.decompose()
            span.unwrap()
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        section = ld.get("articleSection")
        return {
            "title": plain_text(ld.get("headline")) or plain_text(str(soup.find("h1") or "")),
            "dek": plain_text(ld.get("description")),
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")),
            "published": parse_time(ld.get("datePublished")),
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": clean_html(content, self.origin, self.local_link, drop=BODY_DROP, junk_text=JUNK),
            "source": final_url,
            "kicker": plain_text(section[0] if isinstance(section, list) and section else section),
            "related": self.related(soup, path),
        }

    def related(self, soup, path):
        box = soup.select_one(".footer-recommended-section")
        if not box:
            return []
        stories = self.cards(box.select(".display-card"), {self.local_link(self.origin + path)})[:RELATED_LIMIT]
        return [("Recommended", stories)] if stories else []


class Xda(Valnet):
    key = "xda"
    slug = "xda"
    name = "XDA Developers"
    brand = "XDA"
    tagline = "Phones, PCs and tech how-tos"
    accent = "#e0592a"
    origin = "https://www.xda-developers.com"
    group = "Tech"


class AndroidPolice(Valnet):
    key = "androidpolice"
    slug = "androidpolice"
    name = "Android Police"
    brand = "Android Police"
    tagline = "Android news, reviews and guides"
    accent = "#5a8f00"
    origin = "https://www.androidpolice.com"
    group = "Tech"


class HowToGeek(Valnet):
    key = "howtogeek"
    slug = "howtogeek"
    name = "How-To Geek"
    brand = "How-To Geek"
    tagline = "Tech explained: how-tos, Linux, Windows"
    accent = "#2a6db0"
    origin = "https://www.howtogeek.com"
    group = "Tech"


class SimpleFlying(Valnet):
    key = "simpleflying"
    slug = "simpleflying"
    name = "Simple Flying"
    brand = "Simple Flying"
    tagline = "Airlines, aircraft and aviation news"
    accent = "#0b6fa4"
    origin = "https://simpleflying.com"
    group = "Points & travel"
