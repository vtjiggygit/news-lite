"""CNBC. The front page comes from its RSS feeds (top news, technology, investing, world); articles are read
from their pages. CNBC Pro stories are for subscribers (isAccessibleForFree: false) and open on cnbc.com."""

import re
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, NotAvailable, Site, clean_html, ld_json, parse_time, plain_text, story

ORIGIN = "https://www.cnbc.com"
ARTICLE_PATH = re.compile(r"/\d{4}/\d{2}/\d{2}/[a-z0-9-]+\.html")
FEEDS = [("Top news", 100003114), ("Technology", 19854910), ("Investing", 15839069), ("World", 100727362)]
BODY_DROP = ["[class*=RelatedQuotes]", "[class*=InlineImage]", "[class*=PlaceHolder]", "[class*=lazyload]",
             "[class*=InlineVideo]", "[class*=RelatedContent]", "[class*=CreateFreeAccount]", "[class*=Watchlist]"]
JUNK = re.compile(r"(?i)^(?:watch:|watch now|subscribe to cnbc|sign up for|don.t miss:)")


class Cnbc(Site):
    key = "cnbc"
    slug = "cnbc"
    name = "CNBC"
    brand = "CNBC"
    tagline = "Business, markets and economy news"
    accent = "#005594"
    origin = ORIGIN
    group = "Finance"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc in ("www.cnbc.com", "cnbc.com") and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        sections, seen = [], set()
        for name, feed_id in FEEDS:
            xml = self.fetcher.get(f"{ORIGIN}/id/{feed_id}/device/rss/rss.html",
                                   accept="application/rss+xml, application/xml;q=0.9, */*;q=0.8")[1]
            stories = []
            for item in ET.fromstring(xml).findall("./channel/item"):
                link = self.local_link(item.findtext("link"))
                title = plain_text(item.findtext("title"))
                if not link or link in seen or title.lower().startswith("pro:"):
                    continue
                seen.add(link)
                try:
                    published = parsedate_to_datetime(item.findtext("pubDate"))
                except (TypeError, ValueError):
                    published = None
                stories.append(story(title, link, summary=item.findtext("description"), published=published))
            if stories:
                sections.append((name, stories))
        return {"sections": sections}

    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article", "ReportageNewsArticle"})
        if str(ld.get("isAccessibleForFree")).lower() == "false":
            raise NotAvailable("This is a CNBC Pro story for subscribers, so it opens on cnbc.com.")
        groups = [g for g in soup.select(".ArticleBody-articleBody .group")
                  if not g.find_parent(class_="group")]  # groups can nest; take the outer ones
        if not groups:
            raise NotAnArticle(path)
        body = "".join(clean_html(g, ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK) for g in groups)
        # Key points, except ones the story repeats word for word (CNBC often opens with the first one).
        story_text = " ".join(plain_text(body).split())
        points = [li for li in soup.select(".RenderKeyPoints-list li")
                  if " ".join(li.get_text(" ", strip=True).split()) not in story_text]
        if points:
            body = ("<h3>Key points</h3><ul>" + "".join(f"<li>{clean_html(li.decode_contents(), ORIGIN, self.local_link)}</li>"
                                                        for li in points) + "</ul>" + body)
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        section = ld.get("articleSection")
        return {
            "title": plain_text(ld.get("headline")) or plain_text(str(soup.find("h1") or "")),
            "dek": "",
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")),
            "published": parse_time(ld.get("datePublished")),
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": body,
            "source": final_url,
            "kicker": plain_text(section[0] if isinstance(section, list) and section else section),
            "related": [],
        }
