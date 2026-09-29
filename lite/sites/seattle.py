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


# --------------------------------------------------------------------------- FOX 13 Seattle

class Fox13(Site):
    key = "fox13"
    slug = "fox13"
    name = "FOX 13 Seattle"
    brand = "FOX 13"
    tagline = "Seattle news (KCPQ)"
    accent = "#003366"
    origin = "https://www.fox13seattle.com"
    group = "Seattle"
    # Stories: /news/<slug>, /sports/<slug> (videos, shows and station pages have other shapes)
    ARTICLE_PATH = re.compile(r"/(?:news|sports)/[a-z0-9-]{8,}")
    BODY_DROP = ["[class*=livestream]", "[class*=headlines-related]", "[class*=nlw]", "[class*=ad-container]",
                 "[class*=video]"]
    JUNK = re.compile(r"(?i)^(?:get the latest news|download the free fox|sign up (?:for|to get)|"
                      r"subscribe to fox 13|watch fox 13 news|to get the best local news|follow the fox|"
                      r"get updates to this story)")

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in ("www.fox13seattle.com", "fox13seattle.com") and self.ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(self.origin + "/")[1], "lxml")
        skip = soup.find_all(["nav", "footer"])  # (story cards use <header> for their headlines)
        stories = link_stories(soup.body or soup, self.local_link, skip=skip, base=self.origin)
        news = [st for st in stories if "/read/news/" in st["link"]]
        sports = [st for st in stories if "/read/sports/" in st["link"]]
        for st in sports:
            st["kicker"] = "Sports"
        return {"sections": [(n, s) for n, s in (("News", news), ("Sports", sports)) if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article"})
        body = soup.select_one("div.article-body")
        if not ld or body is None or len(body.get_text(strip=True)) < 150:
            raise NotAnArticle(path)
        # The body ends with a "MORE NEWS FROM FOX 13 SEATTLE" list, shown below the article instead.
        more_heading = next((h for h in body.find_all("h2") if h.get_text(strip=True).upper().startswith("MORE NEWS")),
                            None)
        more = []
        if more_heading:
            for el in list(more_heading.find_next_siblings()):
                more.append(el.extract())
            more_heading.decompose()
        og_image = soup.find("meta", property="og:image")
        return {
            "title": plain_text(ld.get("headline")),
            "dek": plain_text(ld.get("description")),
            "byline": ld_authors(ld),
            "published": parse_time(ld.get("datePublished")),
            "image": ld_image(ld) or (og_image.get("content") if og_image else ""),
            "caption": "",
            "body": clean_html(body, self.origin, self.local_link, drop=self.BODY_DROP, junk_text=self.JUNK),
            "source": final_url,
            "kicker": "Sports" if path.startswith("/sports/") else "",
            "related": self.related(soup, more, path),
        }

    def related(self, soup, more, path):
        here = self.local_link(self.origin + path)
        seen, related = {here}, []
        wrapper = BeautifulSoup("<div></div>", "lxml").div
        for el in more:
            wrapper.append(el)
        trending = soup.select_one("section.collection-trending")
        for heading, block in (("More from FOX 13", wrapper), ("Trending", trending)):
            if block is None:
                continue
            stories = [st for st in link_stories(block, self.local_link, min_title=15, base=self.origin)
                       if st["link"] not in seen]
            seen.update(st["link"] for st in stories)
            if stories:
                related.append((heading, stories[:RELATED_LIMIT]))
        return related
