"""Al Jazeera (English). The front page is the stories its homepage renders plus the rest of its public RSS
feed (/xml/rss/all.xml); articles are read from their server-rendered pages. Its recommendations load by
JavaScript after the page, so there is no related section. Live blogs and videos link to the original."""

import re
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, link_stories, parse_time, plain_text, story

ORIGIN = "https://www.aljazeera.com"
FEED = ORIGIN + "/xml/rss/all.xml"
# Articles: /<section>/<yyyy>/<m>/<d>/<slug> (sections: news, features, opinions, economy, sports...)
ARTICLE_PATH = re.compile(r"/(?:news|features|opinions|economy|sports|science-and-technology|climate-crisis)"
                          r"/\d{4}/\d{1,2}/\d{1,2}/[a-z0-9-]+/?")
BODY_DROP = [".recommended", ".container--ads", "[class*=newsletter]", "[class*=more-on]"]
JUNK = re.compile(r"(?i)^(?:recommended stories|list of \d+ items|end of list)")


def section_of(path):
    return path.strip("/").split("/")[0].replace("-", " ").capitalize()


class AlJazeera(Site):
    key = "aljazeera"
    slug = "aljazeera"
    name = "Al Jazeera"
    brand = "Al Jazeera"
    tagline = "World news from Doha"
    accent = "#c8952c"
    origin = ORIGIN
    group = "News"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc in ("www.aljazeera.com", "aljazeera.com") and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(ORIGIN + "/")[1], "lxml")
        top = link_stories(soup.body or soup, self.local_link, skip=soup.find_all(["header", "nav", "footer"]),
                           base=ORIGIN)
        seen = {st["link"] for st in top}
        latest = []
        try:
            xml = self.fetcher.get(FEED, accept="application/rss+xml, application/xml;q=0.9, */*;q=0.8")[1]
            items = ET.fromstring(xml).findall("./channel/item")
        except Exception:
            items = []  # the homepage stories are enough on their own
        for item in items:
            link = self.local_link(item.findtext("link"))
            if not link or link in seen:
                continue
            seen.add(link)
            try:
                published = parsedate_to_datetime(item.findtext("pubDate"))
            except (TypeError, ValueError):
                published = None
            latest.append(story(item.findtext("title"), link, summary=item.findtext("description"),
                                published=published, kicker=item.findtext("category") or ""))
        for st in top:
            st["kicker"] = section_of(st["link"].split("/read", 1)[1])
        return {"sections": [(n, s) for n, s in (("Top stories", top), ("Latest", latest)) if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article", "OpinionNewsArticle"})
        body = soup.select_one("div.wysiwyg")
        if not ld or body is None or len(body.get_text(strip=True)) < 200:
            raise NotAnArticle(path)
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        return {
            "title": plain_text(ld.get("headline")),
            "dek": plain_text(ld.get("description")),
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")),
            "published": parse_time(ld.get("datePublished")),
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": clean_html(body, ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK),
            "source": final_url,
            "kicker": section_of(path),
            "related": [],
        }
