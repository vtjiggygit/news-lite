"""XDA Developers, read from its server-rendered pages. Recommendations come from its "Recommended"
block under each article."""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, parse_time, plain_text, srcset_pick, story

ORIGIN = "https://www.xda-developers.com"
# Articles live at /<multi-word-slug>/; tags, categories and site pages have other shapes.
ARTICLE_PATH = re.compile(r"/[a-z0-9]+(?:-[a-z0-9]+){3,}/?")
# In-body story cards, galleries' controls, product/deal widgets and newsletter boxes.
BODY_DROP = ["[class*=display-card]", "[class*=product]", "[class*=deal]", "[class*=affiliate]",
             "[class*=newsletter]", "[class*=gallery-controls]"]
RELATED_LIMIT = 8


def card_image(card, width=300):
    img = card.find("img")
    if not img:
        return ""
    return (img.get("data-img-url") or srcset_pick(img.get("srcset"), width) or img.get("src") or "").strip()


class Xda(Site):
    key = "xda"
    slug = "xda"
    name = "XDA Developers"
    brand = "XDA"
    tagline = "Phones, PCs and tech how-tos"
    accent = "#e0592a"
    origin = ORIGIN

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc in ("www.xda-developers.com", "xda-developers.com") and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def cards(self, cards, seen):
        stories = []
        for card in cards:
            link_el = card.select_one(".display-card-title a")
            link = self.local_link(link_el.get("href")) if link_el else None
            if not link or link in seen:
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
        soup = BeautifulSoup(self.fetcher.get(ORIGIN + "/")[1], "lxml")
        cards = soup.select(".display-card")
        seen = set()
        top = self.cards([c for c in cards if "home-latest" not in (c.get("class") or [])], seen)
        latest = self.cards([c for c in cards if "home-latest" in (c.get("class") or [])], seen)
        return {"sections": [(n, s) for n, s in (("Latest", top), ("More stories", latest)) if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article", "BlogPosting", "Review", "TechArticle"})
        content = soup.select_one("#article-body")
        if not ld or content is None or len(content.get_text(strip=True)) < 200:
            raise NotAnArticle(path)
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
            "body": clean_html(content, ORIGIN, self.local_link, drop=BODY_DROP),
            "source": final_url,
            "kicker": plain_text(section[0] if isinstance(section, list) and section else section),
            "related": self.related(soup, path),
        }

    def related(self, soup, path):
        box = soup.select_one(".footer-recommended-section")
        if not box:
            return []
        stories = self.cards(box.select(".display-card"), {self.local_link(ORIGIN + path)})[:RELATED_LIMIT]
        return [("Recommended", stories)] if stories else []
