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

from lite.core import (NotAnArticle, Site, clean_html, ld_json, link_stories, parse_time, plain_text,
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
        # Teaser links hold the headline and a summary; take the summary out so it isn't read as headline text.
        summaries = {}
        for el in soup.select("a[href] [class*=teaserSummary]"):
            summaries[self.local_link(el.find_parent("a")["href"])] = el.get_text(" ", strip=True)
            el.decompose()
        stories = link_stories(soup.body or soup, self.local_link, skip=skip, base=self.origin)
        for st in stories:
            st["kicker"] = section_name(st["link"].split("/read", 1)[1])
            st["summary"] = st["summary"] or plain_text(summaries.get(st["link"]))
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
                      r"get updates to this story|click here for more from)")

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
        # Photos sit in a div with their caption in a sibling "info" div; make those real captions.
        for box in body.select("div:has(> img):has(> div.info)"):
            caption = box.select_one(":scope > div.info").get_text(" ", strip=True)
            figure = soup.new_tag("figure")
            figure.append(box.find("img", recursive=False).extract())
            if caption:
                figcaption = soup.new_tag("figcaption")
                figcaption.string = caption
                figure.append(figcaption)
            box.replace_with(figure)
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


# --------------------------------------------------------------------------- KIRO 7

def fusion(page, name):
    """A JSON object an Arc Publishing page assigns to Fusion.<name>, or {}."""
    m = re.search(rf"Fusion\.{name}=(\{{.*?\}});Fusion\.", page, re.S)
    try:
        return json.loads(m.group(1)) if m else {}
    except ValueError:
        return {}


class Kiro7(Site):
    key = "kiro7"
    slug = "kiro7"
    name = "KIRO 7"
    brand = "KIRO 7"
    tagline = "Seattle news (CBS 7)"
    accent = "#0c2c56"
    origin = "https://www.kiro7.com"
    group = "Seattle"
    # Stories: /<section>[/<subsection>]/<slug>/<26-character Arc id>/
    ARTICLE_PATH = re.compile(r"/(?:[a-z0-9-]+/){1,2}[a-z0-9-]+/[A-Z0-9]{26}/?")
    JUNK = re.compile(r"(?i)^(?:download the free kiro 7|sign up for|stream kiro 7|click here to)")

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in ("www.kiro7.com", "kiro7.com") and self.ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def image(self, img, width=400):
        """A resized copy of an Arc image (the resizer needs the signature Arc supplies with each image)."""
        img = img or {}
        auth = (img.get("auth") or {}).get("1")
        ext = (img.get("url") or "").rsplit(".", 1)[-1].lower()
        if auth and img.get("_id") and ext in ("jpg", "jpeg", "png", "webp", "gif"):
            return f"{self.origin}/resizer/v2/{img['_id']}.{ext}?auth={auth}&width={width}"
        return img.get("url") or ""

    def item_story(self, item):
        website = next(iter((item.get("websites") or {}).values()), {})
        link = self.local_link(website.get("website_url") or item.get("canonical_url") or item.get("website_url"))
        if not link or item.get("type") != "story" or (item.get("owner") or {}).get("sponsored"):
            return None
        promo = (item.get("promo_items") or {}).get("basic") or {}
        if promo.get("type") != "image":
            promo = ((promo.get("promo_items") or {}).get("basic")) or {}
        st = story((item.get("headlines") or {}).get("basic"), link, image=self.image(promo),
                   summary=(item.get("description") or {}).get("basic"), published=parse_time(item.get("display_date")),
                   kicker=(website.get("website_section") or {}).get("name") or "")
        st["lead_image"] = self.image(promo, 1000)
        return st

    def lists(self, cache, seen):
        """(query, stories) for each story list in a page's content cache."""
        for key in ("collection-feed", "content-feed", "content-feed-by-chartbeat"):
            for query, entry in (cache.get(key) or {}).items():
                data = (entry or {}).get("data") or {}
                items = data.get("content_elements") if isinstance(data, dict) else data
                stories = []
                for item in items or []:
                    st = self.item_story(item) if isinstance(item, dict) else None
                    if st and st["link"] not in seen:
                        seen.add(st["link"])
                        stories.append(st)
                yield key, query, stories

    def front(self):
        cache = fusion(self.fetcher.get(self.origin + "/")[1], "contentCache")
        top, trending, more = [], [], []
        for key, query, stories in self.lists(cache, set()):
            if key == "collection-feed":
                top.extend(stories)
            elif "/news/trending" in query:
                trending.extend(stories)
            else:
                more.extend(stories)
        sections = [("Top stories", top[:12]), ("Latest", top[12:] + more), ("Trending", trending)]
        return {"sections": [(n, s) for n, s in sections if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        content = fusion(page, "globalContent")
        if content.get("type") != "story" or not content.get("content_elements"):
            raise NotAnArticle(path)
        body = "".join(self.element_html(el) for el in content["content_elements"])
        promo = (content.get("promo_items") or {}).get("basic") or {}
        authors = (content.get("credits") or {}).get("by") or []
        return {
            "title": plain_text((content.get("headlines") or {}).get("basic")),
            "dek": plain_text((content.get("description") or {}).get("basic")),
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if a.get("name")),
            "published": parse_time(content.get("display_date") or content.get("first_publish_date")),
            "image": self.image(promo, 1200) if promo.get("type") == "image" else "",
            "caption": plain_text(promo.get("caption")) if promo.get("type") == "image" else "",
            "body": clean_html(body, self.origin, self.local_link, junk_text=self.JUNK),
            "source": final_url,
            "kicker": plain_text(((content.get("taxonomy") or {}).get("primary_section") or {}).get("name")),
            "related": self.related(page, path),
        }

    def element_html(self, el):
        kind = el.get("type")
        if kind == "text":
            return f"<p>{el.get('content') or ''}</p>"
        if kind == "header":
            level = 2 if (el.get("level") or 2) <= 2 else 3
            return f"<h{level}>{el.get('content') or ''}</h{level}>"
        if kind == "image":
            caption = el.get("caption") or ""
            figcaption = f"<figcaption>{caption}</figcaption>" if caption else ""
            return f'<figure><img src="{html.escape(self.image(el, 1000))}" alt="">{figcaption}</figure>'
        if kind == "list":
            tag = "ol" if el.get("list_type") == "ordered" else "ul"
            items = "".join(f"<li>{item.get('content') or ''}</li>" for item in el.get("items") or []
                            if item.get("type") == "text")
            return f"<{tag}>{items}</{tag}>"
        if kind == "quote":
            inner = "".join(self.element_html(c) for c in el.get("content_elements") or [])
            return f"<blockquote>{inner}</blockquote>"
        if kind == "divider":
            return "<hr>"
        return ""  # videos, embeds, ads, "related" link cards

    def related(self, page, path):
        here = self.local_link(self.origin + path)
        stories = [st for _, _, found in self.lists(fusion(page, "contentCache"), {here}) for st in found]
        return [("Trending", stories[:RELATED_LIMIT])] if stories else []
