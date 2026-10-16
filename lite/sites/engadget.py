"""Engadget. The front page is its homepage's story cards; articles are read from their pages
(/<post id>/<slug>/), whose text sits in the post's "columns-holder" blocks."""

import re
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, img_url, ld_json, link_stories, parse_time, plain_text

ORIGIN = "https://www.engadget.com"
ARTICLE_PATH = re.compile(r"/\d{5,}/[a-z0-9-]+/?")
BODY_DROP = ["[class*=add-on-google]", "[class*=newsletter]", "[class*=affiliate]", "[class*=commerce]"]
JUNK = re.compile(r"(?i)^(?:add engadget on google|if you buy something through a link)")


class Engadget(Site):
    key = "engadget"
    slug = "engadget"
    name = "Engadget"
    brand = "Engadget"
    tagline = "Gadgets, gaming and consumer tech"
    accent = "#5d2bd2"
    origin = ORIGIN
    group = "Tech"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc in ("www.engadget.com", "engadget.com") and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(ORIGIN + "/")[1], "lxml")
        stories = link_stories(soup.body or soup, self.local_link, skip=soup.find_all(["nav", "footer", "header"]),
                               base=ORIGIN)
        dates = self.feed_dates()
        for st in stories:  # cards carry a small "l-intro" crop; the full-width one is "intro"
            st["lead_image"] = st["image"].replace("/l-intro-", "/intro-")
            st["published"] = dates.get(st["link"])
        return {"sections": [(n, s) for n, s in (("Latest", stories[:20]), ("More stories", stories[20:])) if s]}

    def feed_dates(self):
        """{our link: published} for the newest stories, from the RSS feed (the homepage cards have no dates)."""
        try:
            xml = self.fetcher.get(ORIGIN + "/rss.xml", accept="application/rss+xml, application/xml;q=0.9, */*;q=0.8")[1]
            dates = {}
            for item in ET.fromstring(xml).findall("./channel/item"):
                link = self.local_link(item.findtext("link"))
                if link:
                    dates[link] = parsedate_to_datetime(item.findtext("pubDate"))
            return dates
        except Exception:
            return {}

    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        soup = BeautifulSoup(page, "lxml")
        post = soup.select_one("article.news-post")
        if post is None:
            raise NotAnArticle(path)
        ld = ld_json(soup, {"NewsArticle", "Article", "Review", "BlogPosting"})
        body = "".join(clean_html(b, ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK)
                       for b in post.select(".columns-holder"))
        if len(re.sub(r"<[^>]+>", " ", body).split()) < 40:
            raise NotAnArticle(path)
        lead = post.select_one(".lead-image-holder")
        credit = lead.select_one(".gallery-image-credit") if lead else None
        time_el = post.find("time")
        crumb = post.select_one(".breadcrumbs a")
        return {
            # the page's headline (its structured data title-cases it)
            "title": plain_text(post.find("h1").get_text(" ", strip=True) if post.find("h1") else ld.get("headline")),
            "dek": plain_text(str(post.select_one(".subtitle") or "")),
            "byline": ", ".join(a.get_text(strip=True) for a in post.select(".byline-author")),
            "published": parse_time(ld.get("datePublished") or (time_el.get("datetime") if time_el else None)),
            "image": img_url(lead.find("img"), 1000, ORIGIN) if lead else "",
            "caption": credit.get_text(strip=True) if credit else "",
            "body": body,
            "source": final_url,
            "kicker": crumb.get_text(strip=True) if crumb else "",
            "related": [],
        }
