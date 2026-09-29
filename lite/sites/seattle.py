"""Seattle TV stations: KOMO News, KIRO 7 and FOX 13 Seattle.

KOMO and FOX 13 are read from their server-rendered pages. KIRO 7 runs on Arc Publishing, whose pages
embed their content as JSON (Fusion.globalContent for an article, Fusion.contentCache for lists).
Recommendations are each station's "Trending" list.
"""

import html
import json
import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import (NotAnArticle, Site, clean_html, img_url, ld_json, link_stories, parse_time, plain_text,
                       story)

RELATED_LIMIT = 8


def ld_image(ld):
    image = ld.get("image")
    image = image[0] if isinstance(image, list) and image else image
    image = image.get("url") if isinstance(image, dict) else image
    return image if isinstance(image, str) and image.startswith("https://") else ""


def ld_authors(ld):
    authors = ld.get("author") or []
    authors = [authors] if isinstance(authors, dict) else authors
    return ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name"))


def section_name(path):
    parts = [p for p in path.split("/") if p]
    return parts[1].replace("-", " ").capitalize() if len(parts) > 2 and parts[0] == "news" else ""


# --------------------------------------------------------------------------- KOMO

class Komo(Site):
    key = "komo"
    slug = "komo"
    name = "KOMO News"
    brand = "KOMO"
    tagline = "Seattle news (ABC 4)"
    accent = "#0a58a8"
    origin = "https://komonews.com"
    group = "Seattle"
    # Stories: /news/<section>/<slug>; sponsored "spotlight" posts live under /sponsored/.
    ARTICLE_PATH = re.compile(r"/news/[a-z-]+/[a-z0-9-]{12,}")
    BODY_DROP = ["[class*=Primis]", "[class*=AdUnit]", "[class*=Newsletter]", "[class*=RelatedStories]"]
    JUNK = re.compile(r"(?i)^(?:download the free komo news app|sign up for (?:our|the) .*newsletter|"
                      r"stay informed with komo)")

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in ("komonews.com", "www.komonews.com") and self.ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(self.origin + "/")[1], "lxml")
        skip = soup.find_all(["header", "nav", "footer"])
        stories = link_stories(soup.body or soup, self.local_link, skip=skip, base=self.origin)
        for st in stories:
            st["kicker"] = section_name(st["link"].split("/read", 1)[1])
        local = [st for st in stories if st["kicker"] == "Local"]
        other = [st for st in stories if st["kicker"] != "Local"]
        return {"sections": [(n, s) for n, s in (("Local", local), ("More news", other)) if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article"})
        body = soup.select_one("[class^=StoryText_storyText]")
        if not ld or body is None or len(body.get_text(strip=True)) < 150:
            raise NotAnArticle(path)
        return {
            "title": plain_text(ld.get("headline")),
            "dek": "",
            "byline": ld_authors(ld),
            "published": parse_time(ld.get("datePublished")),
            "image": ld_image(ld),
            "caption": "",
            "body": clean_html(body, self.origin, self.local_link, drop=self.BODY_DROP, junk_text=self.JUNK),
            "source": final_url,
            "kicker": plain_text(ld.get("articleSection")),
            "related": self.related(soup, path),
        }

    def related(self, soup, path):
        heading = next((h for h in soup.find_all("h2") if h.get_text(strip=True) == "Trending"), None)
        if heading is None:
            return []
        here = self.local_link(self.origin + path)
        stories = [st for st in link_stories(heading.parent, self.local_link, min_title=15, base=self.origin)
                   if st["link"] != here]
        return [("Trending", stories[:RELATED_LIMIT])] if stories else []
