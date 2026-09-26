"""news.com, which redirects to CNET's news section. Read from CNET's server-rendered (WordPress) pages."""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import (NotAnArticle, Site, clean_html, ld_json, parse_time, plain_text, srcset_pick, story)

ORIGIN = "https://www.cnet.com"
ARTICLE_PATH = re.compile(r"(?:/[a-z0-9-]+){1,3}/[a-z0-9-]{10,}/?")
# Sections that are shopping, video or index pages rather than stories.
NOT_ARTICLE = {"deals", "videos", "pictures", "profiles", "topics", "tags", "newsletters", "about", "sitemaps",
               "gift-guide", "coupons"}
# Inside article bodies: product/price boxes, "shop" buttons, video players, author promos.
BODY_DROP = [".zd-related-stories", "[class*=AuthorBio]", "[class*=author-bio]", "[class*=product]", "[class*=pricing]", "[class*=price-]", "[class*=shop]",
             "[class*=video]", "[class*=author-card]", "[class*=listicle-]", "[class*=cta]", ".wp-block-buttons",
             "[class*=jump-link]", "[class*=table-of-contents]"]
JUNK = re.compile(r"(?i)^(?:watch this|read more|see also|also read|don't miss|more from cnet|"
                  r"cnet'?s? (?:daily|weekly)|get cnet'?s|this story is part of|for more,|related:|"
                  r"subscribe|add cnet as a preferred|jump to\b)")
RELATED_LIMIT = 8


def slug_is_roundup(path):
    """CNET's "best X" roundups and deal posts are affiliate shopping pages."""
    last = [s for s in path.split("/") if s][-1]
    return last.startswith("best-") or "-deals" in last or last.endswith("-deal")


def card_image(card):
    img = card.find("img")
    if not img:
        return ""
    return srcset_pick(img.get("srcset"), 300) or img.get("src") or ""


class Cnet(Site):
    key = "news"
    slug = "cnet"
    name = "CNET"
    brand = "CNET"
    tagline = "Tech news (news.com)"
    accent = "#c8102e"
    origin = ORIGIN

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        segments = [s for s in parts.path.split("/") if s]
        if (parts.netloc in ("www.cnet.com", "cnet.com") and ARTICLE_PATH.fullmatch(parts.path)
                and segments[0] not in NOT_ARTICLE and not slug_is_roundup(parts.path)):
            return parts.path
        return None

    # -- front page
    def front(self):
        soup = BeautifulSoup(self.fetcher.get(ORIGIN + "/news/")[1], "lxml")
        main = soup.find("main") or soup
        seen = set()

        def collect(cards, title_sel, kicker_sel=None, summary_sel=None):
            stories = []
            for card in cards:
                if any(c.startswith(("zd_type-deal", "zd_type-sponsor", "zd_type-commerce")) for c in card.get("class", [])):
                    continue
                link_el = card.select_one(title_sel)
                link = self.local_link(link_el.get("href")) if link_el else None
                if not link or link in seen:
                    continue
                seen.add(link)
                kicker = card.select_one(kicker_sel) if kicker_sel else None
                summary = card.select_one(summary_sel) if summary_sel else None
                time_el = card.find("time")
                stories.append(story(link_el.get_text(" ", strip=True), link, image=card_image(card),
                                     summary=summary.get_text(" ", strip=True) if summary else "",
                                     published=parse_time(time_el.get("datetime")) if time_el else None,
                                     kicker=kicker.get_text(" ", strip=True) if kicker else ""))
            return stories

        sections = [("Top stories", collect(main.select("article.grid-entry"), ".grid-entry__title a",
                                             ".grid-entry__category a", ".grid-entry__excerpt")),
                    ("Latest", collect(main.select("article.entry-archive"), ".entry-title a"))]
        return {"sections": [(n, s) for n, s in sections if s]}

    # -- article page
    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article", "ReviewNewsArticle", "BlogPosting", "TechArticle", "Review"})
        bodies = soup.select("div.entry-content")
        content = max(bodies, key=lambda el: len(el.get_text()), default=None)
        if not ld or content is None or len(content.get_text(strip=True)) < 200:
            raise NotAnArticle(path)
        related = self.related(soup, path)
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
            "body": clean_html(content, ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK),
            "source": final_url,
            # articleSection is a list or a comma-separated string; the first entry is the main one
            "kicker": plain_text(section[0] if isinstance(section, list) and section else section).split(",")[0],
            "related": related,
        }

    def related(self, soup, path):
        """CNET's own "Related Stories" box under the article."""
        box = soup.select_one(".zd-related-stories")
        if not box:
            return []
        stories, seen = [], {self.local_link(ORIGIN + path)}
        for a in box.select("a[href]"):
            link = self.local_link(a.get("href"))
            title = a.get_text(" ", strip=True)
            if not link or link in seen or len(title) < 12 or len(stories) >= RELATED_LIMIT:
                continue
            seen.add(link)
            card = a.find_parent(["li", "article", "div"]) or a
            stories.append(story(title, link, image=card_image(card)))
        return [("Related stories", stories)] if stories else []
