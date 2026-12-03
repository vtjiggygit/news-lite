"""GSMArena, read from its mobile pages (m.gsmarena.com, where it sends phone browsers). News and reviews
are shown; phone spec sheets link to the original. Recommendations are the "Related" and "Recommended"
lists under each article."""

import re
import urllib.parse
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from lite.core import (NotAnArticle, Site, clean_html, img_url, ld_json, link_stories, parse_time, plain_text,
                       story)

ORIGIN = "https://m.gsmarena.com"
IMAGES = "https://fdn.gsmarena.com/imgroot/"
# News: /<slug>-news-<id>.php; reviews: /<slug>-review-<id>.php, with later pages at ...-review-<id>p<n>.php
ARTICLE_PATH = re.compile(r"/[a-z0-9_]+-(?:news|review)-\d+(?:p\d+)?\.php")
REVIEW_PAGE = re.compile(r"-review-(\d+)(?:p(\d+))?\.php$")
# The hero photo repeats the article's lead image, which is shown above the body.
BODY_DROP = [".hero-image", "[class*=adsbygoogle]", "[class*=pricing]", "[class*=poll]"]
RELATED_LISTS = ("Related", "Recommended")
RELATED_LIMIT = 6


class GsmArena(Site):
    key = "gsmarena"
    slug = "gsmarena"
    name = "GSMArena"
    brand = "GSMArena"
    tagline = "Phone news, reviews and specs"
    accent = "#d50000"
    origin = ORIGIN
    group = "Tech"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN + "/", url or ""))
        if parts.netloc in ("m.gsmarena.com", "www.gsmarena.com", "gsmarena.com") and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        home = BeautifulSoup(self.fetcher.get(ORIGIN + "/")[1], "lxml")
        news = BeautifulSoup(self.fetcher.get(ORIGIN + "/news.php3")[1], "lxml")
        top = [st for st in link_stories(home, self.local_link) if "-news-" in st["link"]]
        reviews = [st for st in link_stories(home, self.local_link) if "-review-" in st["link"]]
        seen = {st["link"] for st in top + reviews}
        latest = []
        for item in news.select("div.news-item"):
            a = item.find("a", href=True)
            link = self.local_link(a["href"]) if a else None
            title = item.find(["h2", "h3"])
            if not link or not title or link in seen:
                continue
            seen.add(link)
            date = item.select_one(".sub-hl")
            st = story(title.get_text(" ", strip=True), link, image=img_url(item.find("img")),
                       published=parse_time(_date(date.get_text(strip=True))) if date else None)
            st["lead_image"] = st["image"]
            latest.append(st)
        sections = [("Top news", top), ("Latest news", latest), ("Reviews", reviews)]
        return {"sections": [(name, stories) for name, stories in sections if stories]}

    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        # Some pictures' addresses still carry the site's template placeholder for its image host.
        page = page.replace("<#BasePicLoc#>", "https://fdn2.gsmarena.com/vv/").replace("&lt;#BasePicLoc#&gt;", "https://fdn2.gsmarena.com/vv/")
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article"})
        if not ld:  # reviews describe the phone (a Product) with the review nested inside it
            product = ld_json(soup, {"Product"})
            ld = dict(product.get("review") or {}, image=product.get("image"))
            ld.setdefault("headline", ld.get("name"))
        body = soup.select_one("#review-body")
        if body is None or len(body.get_text(strip=True)) < 200:
            raise NotAnArticle(path)
        # Gallery thumbnails open a pop-up through JavaScript; show the large picture instead.
        for a in body.select("a[onclick*=ShowImg]"):
            m = re.search(r"ShowImg2?\(\s*[\"']([^\"']+)", a["onclick"])
            img = a.find("img")
            if m and img:
                img["src"] = IMAGES + m.group(1)
                img.attrs.pop("srcset", None)
                a.replace_with(img)
        author = ld.get("author") or {}
        author = author[0] if isinstance(author, list) and author else author
        byline = plain_text(author.get("name")) if isinstance(author, dict) else ""
        if not byline and soup.select_one(".reviewer"):
            byline = soup.select_one(".reviewer").get_text(" ", strip=True)
        published = parse_time(ld.get("datePublished"))
        if not published and soup.select_one(".dtreviewed"):
            published = parse_time(_date(soup.select_one(".dtreviewed").get_text(strip=True)))
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        title = plain_text(ld.get("headline")) or plain_text(str(soup.find("h1") or ""))
        html_body = clean_html(body, ORIGIN + "/", self.local_link, drop=BODY_DROP)
        review = REVIEW_PAGE.search(path)
        if review:
            page_no = int(review.group(2) or 1)
            pages = {o.get("value") for o in soup.select("select option") if o.get("value")}
            next_page = f"{path[:review.start()]}-review-{review.group(1)}p{page_no + 1}.php"
            if next_page.lstrip("/") in pages:
                html_body += f'<p><a href="{self.local_link(next_page)}"><strong>Continue to the next page ›</strong></a></p>'
            section = soup.select_one("select option[selected]")
            if page_no > 1 and section:
                title = f"{title} — {section.get_text(' ', strip=True)}"
        return {
            "title": title,
            "dek": plain_text(ld.get("description")),
            "byline": byline,
            "published": published,
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": html_body,
            "source": final_url.replace("://m.", "://www.", 1),
            "kicker": "Review" if review else "News",
            "related": self.related(soup, path),
        }

    def related(self, soup, path):
        here = self.local_link(ORIGIN + path)
        related, seen = [], {here}
        for heading in soup.find_all("h2"):
            name = heading.get_text(" ", strip=True)
            if name not in RELATED_LISTS:
                continue
            stories = []
            for el in heading.next_elements:
                if getattr(el, "name", None) == "h2":
                    break
                if getattr(el, "name", None) == "a" and el.get("href") and el.find("h3"):
                    link = self.local_link(el["href"])
                    if link and link not in seen:
                        seen.add(link)
                        stories.append(story(el.find("h3").get_text(" ", strip=True), link, image=img_url(el.find("img"))))
            if stories:
                related.append((name, stories[:RELATED_LIMIT]))
        return related


def _date(text):
    """"29 September 2026" → ISO date, for parse_time."""
    m = re.fullmatch(r"(\d{1,2}) ([A-Za-z]+) (\d{4})", text or "")
    months = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
              "november", "december"]
    if not m or m.group(2).lower() not in months:
        return None
    when = f"{m.group(3)}-{months.index(m.group(2).lower()) + 1:02d}-{int(m.group(1)):02d}T12:00:00+00:00"
    # GSMArena dates by its own (European) day, so today's noon UTC can still be hours ahead: leave such a story
    # undated, and the front's first-seen time stands in for it.
    return when if parse_time(when) <= datetime.now(timezone.utc) else None
