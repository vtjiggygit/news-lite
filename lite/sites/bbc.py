"""BBC News. The front page and each article's "more stories" list come from the Next.js data the pages
embed; article bodies are read from the server-rendered blocks (data-component="text-block" and so on).
Recommendations are the article's own links box plus the BBC's onward-journey list."""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, next_data, parse_time, plain_text, story

ORIGIN = "https://www.bbc.com"
# News articles: /news/articles/<id> (sport pages are laid out differently and open on the BBC)
ARTICLE_PATH = re.compile(r"/news/articles/[a-z0-9]+")
BODY_BLOCKS = {"text-block", "image-block", "subheadline-block", "list-block"}
SKIP_SECTIONS = {"Most watched"}
BODY_DROP = ["[class*=hide-when-no-script]"]
RELATED_LIMIT = 8


def is_promo(block):
    """The newsletter banner (an image block) and its "Sign up here" line (a text block)."""
    img = block.find("img", alt=re.compile(r"(?i)newsletter"))
    return bool(img or block.find("a", href=re.compile(r"/newsletters/")))


def item_story(item, local_link):
    link = local_link(item.get("href"))
    if not link or item.get("isLiveNow"):
        return None
    meta = item.get("metadata") or {}
    image = ((((item.get("image") or {}).get("model") or {}).get("blocks")) or {}).get("src") or ""
    topics = meta.get("topics") or []
    st = story(item.get("title"), link, image=image, summary=item.get("description"),
               published=parse_time(meta.get("firstUpdated") or meta.get("lastUpdated")),
               kicker=topics[0] if topics else "")
    st["lead_image"] = image.replace("/news/480/", "/news/800/")
    return st


def page_resource(data):
    page = (((data.get("props") or {}).get("pageProps") or {}).get("page")) or {}
    return next(iter(page.values()), {}) if isinstance(page, dict) else {}


class Bbc(Site):
    key = "bbc"
    slug = "bbc"
    name = "BBC News"
    brand = "BBC"
    tagline = "World and UK news"
    accent = "#b80000"
    origin = ORIGIN
    group = "News"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc in ("www.bbc.com", "bbc.com", "www.bbc.co.uk", "bbc.co.uk") and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        home = page_resource(next_data(self.fetcher.get(ORIGIN + "/news")[1]))
        sections, seen = [], set()
        for section in home.get("sections") or []:
            name = plain_text(section.get("title")) or "Top stories"
            if name in SKIP_SECTIONS:
                continue
            stories = []
            for item in section.get("content") or []:
                st = item_story(item, self.local_link)
                if st and st["link"] not in seen:
                    seen.add(st["link"])
                    stories.append(st)
            if stories and sections and sections[-1][0] == name:
                sections[-1][1].extend(stories)  # untitled sections at the top all belong to "Top stories"
            elif stories:
                sections.append((name, stories))
        return {"sections": sections}

    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "ReportageNewsArticle", "Article"})
        article = soup.find("article")
        blocks = [el for el in (article.find_all(attrs={"data-component": True}) if article else [])
                  if el.get("data-component") in BODY_BLOCKS and not is_promo(el)]
        if not ld or not blocks:
            raise NotAnArticle(path)
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        topics = [t.get_text(" ", strip=True) for t in soup.select("[data-component=tag-list-block] a")]
        return {
            "title": plain_text(ld.get("headline")),
            "dek": "",
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")),
            "published": parse_time(ld.get("datePublished")),
            "image": "",  # the lead photo is the first image block in the body
            "caption": "",
            "body": "".join(clean_html(b, ORIGIN, self.local_link, drop=BODY_DROP) for b in blocks),
            "source": final_url,
            "kicker": topics[0] if topics else "",
            "related": self.related(soup, page, path),
        }

    def related(self, soup, page, path):
        here = self.local_link(ORIGIN + path)
        seen, related = {here}, []
        box = []
        for a in soup.select("[data-component=links-block] a[href]"):
            link = self.local_link(a["href"])
            title = (a.find("h2") or a).get_text(" ", strip=True)
            img = a.find("img")
            if link and link not in seen and title:
                seen.add(link)
                box.append(story(title, link, image=(img.get("src") or "") if img else ""))
        if box:
            related.append(("Related", box[:RELATED_LIMIT]))
        more = []
        for group in page_resource(next_data(page)).get("onwardJourney") or []:
            for item in (group or {}).get("content") or []:
                st = item_story(item, self.local_link)
                if st and st["link"] not in seen:
                    seen.add(st["link"])
                    more.append(st)
        if more:
            related.append(("More from BBC News", more[:RELATED_LIMIT]))
        return related
