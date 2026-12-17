"""Finance news outlets, added for the links on Classic Finance (finance.vtjiggy.duckdns.org), whose news comes
from Yahoo Finance's headline feeds: Yahoo Finance itself, The Motley Fool, Trefis and Stocktwits.
(24/7 Wall St. is a WordPress outlet in wp_sites.py; TheStreet is a feed-only outlet in loyaltylobby.py.)
"""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, link_stories, next_data, parse_time, plain_text, story

RELATED_LIMIT = 8
ARTICLE_TYPES = {"NewsArticle", "Article", "BlogPosting", "ReportageNewsArticle", "AnalysisNewsArticle",
                 "OpinionNewsArticle", "VideoObject"}


def ld_fields(ld):
    """(byline, published, image) from a schema.org article."""
    authors = ld.get("author") or []
    authors = [authors] if isinstance(authors, dict) else authors
    byline = ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name"))
    image = ld.get("image") or ld.get("thumbnailUrl")
    image = image[0] if isinstance(image, list) and image else image
    image = image.get("url") if isinstance(image, dict) else image
    return byline, parse_time(ld.get("datePublished") or ld.get("uploadDate")), \
        image if isinstance(image, str) and image.startswith("https://") else ""


class HtmlOutlet(Site):
    """An outlet read from its pages: articles match `article_path` on the outlet's own host."""
    group = "Finance"
    article_path = re.compile(r"/.+")

    @property
    def hosts(self):
        host = urllib.parse.urlsplit(self.origin).netloc
        return {host, host.removeprefix("www."), "www." + host.removeprefix("www.")}

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in self.hosts and self.article_path.fullmatch(parts.path):
            return parts.path
        return None

    def related_from(self, soup, heading_text, path, label=None):
        """Stories under a page heading ("Recommended Stories"), by finding the heading's smallest container
        that links to at least three of this outlet's articles."""
        heading = next((h for h in soup.find_all(["h2", "h3", "h4"]) if h.get_text(" ", strip=True) == heading_text), None)
        if heading is None:
            return []
        block = heading
        while block.parent is not None and len({self.local_link(a["href"]) for a in block.find_all("a", href=True)} - {None}) < 3:
            block = block.parent
        here = self.local_link(self.origin + path)
        stories = [st for st in link_stories(block, self.local_link, min_title=15, base=self.origin) if st["link"] != here]
        return [(label or heading_text, stories[:RELATED_LIMIT])] if stories else []


# ------------------------------------------------------------------------------------------------ Yahoo Finance

class YahooFinance(HtmlOutlet):
    key = "yahoofinance"
    slug = "yahoofinance"
    name = "Yahoo Finance"
    brand = "Yahoo Finance"
    tagline = "Markets, stocks and business news"
    accent = "#6001d2"
    origin = "https://finance.yahoo.com"
    # Articles and videos: /<section…>/articles/<slug>-<id>.html, /video/<slug>-<id>.html, /news/<slug>-<id>.html;
    # partner teasers: /m/<uuid>/<slug>.html
    article_path = re.compile(r"/(?:[a-z0-9-]+/)*(?:articles|video|news)/[a-z0-9-]+-\d+\.html"
                              r"|/m/[0-9a-f-]{36}/[^/]+\.html")
    BODY_DROP = ["[class*=sdaContainer]", "[class*=skeleton]", "[class*=loader]", "[class*=placeholder]"]
    JUNK = re.compile(r"(?i)^(?:story continues|view comments|read more:|related:|click here to read|"
                      r"sign up for|for the latest|want the latest)")

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(self.origin + "/topic/latest-news/")[1], "lxml")
        stories = link_stories(soup.body or soup, self.local_link, skip=soup.find_all(["nav", "footer"]), base=self.origin)
        return {"sections": [(n, s) for n, s in (("Latest news", stories[:25]), ("More news", stories[25:])) if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, ARTICLE_TYPES)
        # Yahoo serves two article layouts at random (2026-12-16): the older one's .bodyItems-wrapper, or one with
        # hashed class names whose body is marked data-testid="articleContent.body"
        parts = soup.select(".bodyItems-wrapper") or soup.select("[data-testid='articleContent.body']")
        if not ld or not parts:
            raise NotAnArticle(path)
        byline, published, image = ld_fields(ld)
        body = "".join(clean_html(p, self.origin, self.local_link, drop=self.BODY_DROP, junk_text=self.JUNK) for p in parts)
        words = len(re.sub(r"<[^>]+>", " ", body).split())
        if words < 80:
            # A partner's teaser (Investor's Business Daily and the like): Yahoo shows a line or two and links out.
            out = soup.find("a", href=True, string=re.compile(r"(?i)continue reading|read (?:the )?(?:full|more)|view (?:the )?article"))
            if out is not None:
                body += (f'<p><a href="{out["href"]}">Continue reading on the publisher\'s site ↗</a></p>')
        return {
            "title": plain_text(ld.get("headline") or ld.get("name")) or plain_text(str(soup.find("h1") or "")),
            "dek": "",
            "byline": byline,
            "published": published,
            "image": image,
            "caption": "",
            "body": body,
            "source": final_url.split("?")[0],
            "kicker": plain_text(ld.get("articleSection") if isinstance(ld.get("articleSection"), str) else ""),
            "related": self.related_from(soup, "Recommended Stories", path),
        }


# ------------------------------------------------------------------------------------------------ The Motley Fool

class MotleyFool(HtmlOutlet):
    key = "fool"
    slug = "fool"
    name = "The Motley Fool"
    brand = "Motley Fool"
    tagline = "Stock analysis and investing ideas"
    accent = "#3d7a2a"
    origin = "https://www.fool.com"
    # Articles: /<section>[/<subsection>]/<yyyy>/<mm>/<dd>/<slug>/
    article_path = re.compile(r"/[a-z0-9-]+(?:/[a-z0-9-]+)?/\d{4}/\d{2}/\d{2}/[a-z0-9-]+/?")
    BODY_DROP = ["[class*=pitch]", "[class*=promo]", "[class*=interad]", "[class*=newsletter]", "[class*=disclosure]",
                 "[class*=company-card]", "[class*=ticker-]", "[class*=video]", "[class*=article-pitch]"]
    JUNK = re.compile(r"(?i)^(?:should you (?:invest|buy)|before you buy stock in|stock advisor (?:returns|provides)|"
                      r"\*stock advisor returns|the motley fool has (?:positions|a disclosure)|see the \d+ stocks|"
                      r"consider when|now, it.s worth noting|the motley fool recommends)")

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(self.origin + "/investing-news/")[1], "lxml")
        stories = link_stories(soup.body or soup, self.local_link, skip=soup.find_all(["nav", "footer", "header"]),
                               base=self.origin)
        return {"sections": [("Investing news", stories)]} if stories else {"sections": []}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, ARTICLE_TYPES)
        body = soup.select_one("#article-body, .article-body")
        if not ld or body is None or len(body.get_text(strip=True)) < 200:
            raise NotAnArticle(path)
        byline, published, image = ld_fields(ld)
        return {
            "title": plain_text(ld.get("headline")),
            "dek": plain_text(ld.get("description")),
            "byline": byline,
            "published": published,
            "image": image,
            "caption": "",
            "body": clean_html(body, self.origin, self.local_link, drop=self.BODY_DROP, junk_text=self.JUNK),
            "source": final_url,
            "kicker": "",
            "related": [],
        }


# ------------------------------------------------------------------------------------------------ Trefis

class Trefis(HtmlOutlet):
    key = "trefis"
    slug = "trefis"
    name = "Trefis"
    brand = "Trefis"
    tagline = "Stock analysis and valuation"
    accent = "#1c6fb5"
    origin = "https://www.trefis.com"
    # Articles: [/stock/<ticker>]/articles/<id>/<slug>/<yyyy-mm-dd>
    article_path = re.compile(r"(?:/stock/[a-z0-9.-]+)?/articles/\d+/[a-z0-9-]+/\d{4}-\d{2}-\d{2}/?")
    BODY_DROP = ["[class*=subscribe]", "[class*=signup]", "[class*=promo]", "[class*=newsletter]", "[class*=share]"]
    # Its closing pitch for the paid "High Quality Portfolio"
    JUNK = re.compile(r"(?i)^(?:invest with trefis|see all trefis|you may also like|related:|sign up for|"
                      r"our purpose is to inform you|there is a smarter approach)|trefis high quality \(hq\) portfolio|"
                      r"the hq portfolio is the place")

    def front(self):
        # The homepage draws its lists with JavaScript; /articles has them in the page.
        soup = BeautifulSoup(self.fetcher.get(self.origin + "/articles")[1], "lxml")
        stories = link_stories(soup.body or soup, self.local_link, skip=soup.find_all(["nav", "footer", "header"]), base=self.origin)
        return {"sections": [("Latest", stories)]} if stories else {"sections": []}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, ARTICLE_TYPES)
        body = max(soup.select("div.post"), key=lambda el: len(el.get_text(strip=True)), default=None)
        if body is None or len(body.get_text(strip=True)) < 200:
            raise NotAnArticle(path)
        byline, published, image = ld_fields(ld)
        return {
            "title": plain_text(ld.get("headline")) or plain_text(str(soup.find("h1") or "")),
            "dek": plain_text(ld.get("description")),
            "byline": byline,
            "published": published,
            "image": image,
            "caption": "",
            "body": clean_html(body, self.origin, self.local_link, drop=self.BODY_DROP, junk_text=self.JUNK),
            "source": final_url,
            "kicker": "",
            "related": [],
        }


# ------------------------------------------------------------------------------------------------ Stocktwits

class Stocktwits(HtmlOutlet):
    key = "stocktwits"
    slug = "stocktwits"
    name = "Stocktwits"
    brand = "Stocktwits"
    tagline = "Market-moving stock news"
    accent = "#1f7ae0"
    origin = "https://stocktwits.com"
    # Articles: /news-articles/<category>/<subcategory>/<slug>/<id>
    article_path = re.compile(r"/news-articles/[a-z0-9-]+/[a-z0-9-]+/[a-z0-9-]+/[A-Za-z0-9_-]{6,}/?")
    BODY_DROP = ["[class*=newsletter]", "[class*=cta]"]
    JUNK = re.compile(r"(?i)^(?:also see:|read also:|read next:|for updates and corrections|"
                      r"for updates, corrections)")

    def item_link(self, item):
        category = ((item.get("category") or {}).get("name") or "news").lower().replace(" ", "-")
        sub = ((item.get("subcategory") or {}).get("name") or "general").lower().replace(" ", "-")
        if not item.get("url_slug") or not item.get("sid"):
            return None
        return self.local_link(f"{self.origin}/news-articles/{category}/{sub}/{item['url_slug']}/{item['sid']}")

    def item_story(self, item):
        link = self.item_link(item)
        if not link:
            return None
        image = item.get("featured_image") or item.get("image_url") or ""
        st = story(item.get("headline"), link, image=image, summary=item.get("summary") or item.get("meta_description"),
                   published=parse_time(item.get("created_at")),
                   kicker=((item.get("subcategory") or {}).get("name") or (item.get("category") or {}).get("name") or ""))
        st["lead_image"] = image
        return st

    def front(self):
        props = (next_data(self.fetcher.get(self.origin + "/news-articles")[1]).get("props") or {}).get("pageProps") or {}
        stories = [st for st in map(self.item_story, props.get("articles") or []) if st]
        return {"sections": [("Latest", stories)]}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        data = ((next_data(page).get("props") or {}).get("pageProps") or {}).get("initialData") or {}
        art = data.get("article") or {}
        if not art.get("content"):
            raise NotAnArticle(path)
        here = self.local_link(self.origin + path)
        related = [st for st in map(self.item_story, data.get("relatedArticles") or []) if st and st["link"] != here]
        return {
            "title": plain_text(art.get("headline")),
            "dek": plain_text(art.get("summary")),
            "byline": plain_text((art.get("author") or {}).get("name")),
            "published": parse_time(art.get("created_at")),
            "image": art.get("featured_image") or art.get("image_url") or "",
            "caption": plain_text((art.get("featured_image_attributes") or {}).get("alt_text")),
            "body": clean_html(art["content"], self.origin, self.local_link, drop=self.BODY_DROP, junk_text=self.JUNK),
            "source": final_url,
            "kicker": plain_text((art.get("subcategory") or {}).get("name")),
            "related": [("Related", related[:RELATED_LIMIT])] if related else [],
        }

