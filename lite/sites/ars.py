"""Ars Technica, read from its server-rendered pages (its WordPress API refuses outside requests).
Ars doesn't list recommendations under its articles, so there is no related section."""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, link_stories, parse_time, plain_text

ORIGIN = "https://arstechnica.com"
# Articles live at /<section>/<yyyy>/<mm>/<slug>/ (long reads can continue at .../<slug>/2/).
ARTICLE_PATH = re.compile(r"/[a-z-]+/\d{4}/\d{2}/[a-z0-9-]+/(?:\d+/)?")
SECTIONS = {"ai": "AI", "tech-policy": "Tech policy", "gadgets": "Gadgets", "science": "Science", "space": "Space",
            "cars": "Cars", "security": "Security", "gaming": "Gaming", "culture": "Culture", "health": "Health",
            "information-technology": "IT", "apple": "Apple", "google": "Google", "features": "Features"}
# .pswp-caption-content is the lightbox's second copy of each photo caption.
BODY_DROP = [".pswp-caption-content", "[class*=ad-wrapper]", "[class*=ars-interlude]", "[class*=teads]",
             "[class*=gallery-thumbnail]", "[class*=author-bio]", "[class*=post-meta]"]
JUNK = re.compile(r"(?i)^(?:listing image by|reader comments|ars video)")


def section_of(path):
    return SECTIONS.get(path.strip("/").split("/")[0], "")


class ArsTechnica(Site):
    key = "ars"
    slug = "ars"
    name = "Ars Technica"
    brand = "Ars"
    tagline = "Technology, science and tech policy"
    accent = "#ff4e00"
    origin = ORIGIN
    group = "Tech"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        path = parts.path if parts.path.endswith("/") else parts.path + "/"
        return path if parts.netloc == "arstechnica.com" and ARTICLE_PATH.fullmatch(path) else None

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(ORIGIN + "/")[1], "lxml")
        skip = soup.find_all(["header", "nav", "footer"])
        stories = link_stories(soup.body or soup, self.local_link, skip=skip)
        for st in stories:
            st["kicker"] = section_of(st["link"].split("/read", 1)[1])
        return {"sections": [("Latest", stories)]}

    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article", "BlogPosting"})
        parts = soup.select("div.post-content")
        if not ld or not parts or sum(len(p.get_text(strip=True)) for p in parts) < 200:
            raise NotAnArticle(path)
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        body = "".join(clean_html(p, ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK) for p in parts)
        next_page = soup.select_one("a.page-numbers.next, nav.page-numbers a[rel=next], a[rel=next]")
        next_link = self.local_link(next_page.get("href")) if next_page else None
        if next_link:
            body += f'<p><a href="{next_link}"><strong>Continue to the next page ›</strong></a></p>'
        return {
            "title": plain_text(ld.get("headline")) or plain_text(str(soup.find("h1") or "")),
            "dek": plain_text(ld.get("description")),
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")),
            "published": parse_time(ld.get("datePublished")),
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": body,
            "source": final_url,
            "kicker": section_of(path),
            "related": [],
        }
