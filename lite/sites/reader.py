"""A reader for outlets whose front page comes from their RSS/Atom feeds and whose articles are read from their
own pages, for the outlets added on 2026-11-19 (lite/sites/more_*.py).

An article's text is the blocks matching the outlet's `body_selector` when it has one, else the page's main block
of paragraphs, found as the general reader finds it (lite/sites/web.py). Headline, byline, date and picture come
from the page's schema.org data and meta tags. Pages marked as not free to read (isAccessibleForFree: false) aren't
shown; they link to the original.
"""

import collections
import copy
import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAvailable, clean_html, ld_json, parse_time, plain_text
from lite.sites.feeds import get_page
from lite.sites.newsrooms import FeedFront
from lite.sites.web import BODY_DROP, main_text

ARTICLE_TYPES = {"NewsArticle", "Article", "BlogPosting", "ReportageNewsArticle", "AnalysisNewsArticle",
                 "OpinionNewsArticle", "TechArticle", "Report", "LiveBlogPosting"}
# Promotions and plumbing written as ordinary paragraphs, on most outlets
JUNK = re.compile(r"(?i)^(?:sign up (?:for|to)|subscribe (?:to|for|now)|follow (?:us|\w+ on)|download (?:the|our) app|"
                  r"read more:|related:|also read|recommended:|more from|advertisement$|story continues below|"
                  r"click here to|join (?:our|the) (?:whatsapp|telegram)|get the latest|this article (?:was|is) "
                  r"(?:originally|republished))")
PAID = {"false", "http://schema.org/false", "https://schema.org/false"}
FREE = {"true", "http://schema.org/true", "https://schema.org/true"}
# Share bars and social buttons, whatever their capitalisation ("artShare"), on top of web.BODY_DROP
SHARING = ["[class*=share i]", "[class*=social i]", "[class*=follow-us i]"]
# Deal round-ups and shopping posts are readable but kept off front pages, like CNET's and PCWorld's.
DEALS = re.compile(r"(?i)(?:^|[/-])(?:deals?|sales?|black-friday|cyber-monday|prime-day|coupons?|promo-codes?|"
                   r"best-buys?|discount)(?:[/-]|\.html|$)")


def ld_people(ld):
    authors = ld.get("author") or []
    authors = [authors] if isinstance(authors, dict) else authors
    return ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name"))


def ld_picture(ld):
    image = ld.get("image") or ld.get("thumbnailUrl")
    image = image[0] if isinstance(image, list) and image else image
    image = image.get("url") if isinstance(image, dict) else image
    return image if isinstance(image, str) and image.startswith("https://") else ""


def without_title_heading(body, title):
    """The body without a first heading that only repeats the headline (NASA's posts open with one, after their
    own "2 min read")."""
    first = re.match(r"(?:\s*(?:<p>)?\s*\d+\s+min(?:ute)?s?\s+read\s*(?:</p>)?)?\s*<h[23]>(.*?)</h[23]>", body,
                     re.S | re.I)
    if first and plain_text(first.group(1)).strip().lower() == plain_text(title).strip().lower():
        return body[first.end():]
    return body


def paragraph_chunks(soup):
    """The article's text when it comes in chunks with ads between them (Android Authority): every element
    shaped like (same tag and classes as) the one whose paragraphs hold the most words, outermost only."""
    words = collections.Counter()
    for p in soup.find_all("p"):
        text = p.get_text(" ", strip=True)
        if len(text) > 30 and p.parent is not None:
            words[(p.parent.name, tuple(p.parent.get("class") or ()))] += len(text.split())
    if not words:
        return []
    name, classes = words.most_common(1)[0][0]
    chunks = [el for el in soup.find_all(name) if tuple(el.get("class") or ()) == classes]
    return [el for el in chunks if not any(parent in chunks for parent in el.parents)]


def picture_name(url):
    """A picture's file name without size suffixes, through image proxies (Next.js's /_next/image/?url=...), so
    the same photo at two sizes or in two folders compares equal."""
    parts = urllib.parse.urlsplit(url or "")
    inner = urllib.parse.parse_qs(parts.query).get("url")
    if inner:
        parts = urllib.parse.urlsplit(inner[0])
    name = parts.path.rstrip("/").rsplit("/", 1)[-1].lower()
    name = re.sub(r"(\.(jpe?g|png|webp|gif|avif))+$", "", name)
    return re.sub(r"([-_]\d+x\d+|[-_]scaled|@\dx)+$", "", name)


def without_lead_picture(body, image):
    """The body without its first copy of the article's lead picture, which is already shown above it (Hindustan
    Times and Prince of Travel repeat it)."""
    name = picture_name(image)
    if len(name) < 8 or name not in body.lower():
        return body
    soup = BeautifulSoup(body, "html.parser")
    for img in soup.find_all("img"):
        if picture_name(img.get("src")) == name:
            (img.find_parent("figure") or img).decompose()
            return str(soup)
    return body


def without_repeated_captions(body):
    """The body without paragraphs that only repeat a picture's caption (ABC Australia prints each caption
    twice)."""
    soup = BeautifulSoup(body, "html.parser")
    captions = {" ".join(c.get_text(" ", strip=True).split()) for c in soup.find_all("figcaption")}
    repeats = [p for p in soup.find_all("p") if " ".join(p.get_text(" ", strip=True).split()) in captions]
    for p in repeats:
        p.decompose()
    return str(soup) if repeats else body


def dek_unless_repeated(dek, body):
    """The summary, unless the story opens with it (CBC's and others' summary is their first paragraph)."""
    first = re.search(r"<p>(.*?)</p>", body, re.S)
    words = lambda text: " ".join(re.sub(r"[^\w ]+", " ", text.lower()).split())
    lead = words(plain_text(first.group(1))) if first else ""
    return "" if dek and lead and (lead.startswith(words(dek)[:120]) or words(dek).startswith(lead[:120])) else dek


class FeedReader(FeedFront):
    extra = True             # one of the outlets behind the "More outlets" switch
    body_selector = ""       # CSS selector of the article's text blocks ("" = the page's main block of paragraphs)
    body_drop = ()           # extra selectors removed from the text, on top of the usual promos (web.BODY_DROP)
    junk_text = None         # extra regex for boilerplate paragraphs, on top of JUNK
    front_skip = None        # regex for article links kept off the front page
    chunked = False          # True when the text comes in several same-shaped blocks (see paragraph_chunks)
    harmless_class = None    # regex for class names that look like ad slots to clean_html but hold the text
    min_words = 40           # shorter pages are videos, galleries or teasers, not articles (breaking news can be 50)
    per_section = 25         # stories kept from each feed
    extra_hosts = ()         # other hosts the outlet's links use

    @property
    def hosts(self):
        host = urllib.parse.urlsplit(self.origin).netloc
        return {host, host.removeprefix("www."), "www." + host.removeprefix("www."), *self.extra_hosts}

    def __init__(self):
        super().__init__()
        self.paid = set()  # links found to be for subscribers only: kept off the front page from then on

    def front(self):
        front = super().front()
        sections = []
        for name, stories in front["sections"]:
            kept = [st for st in stories if st["link"] not in self.paid
                    and not (self.front_skip and self.front_skip.search(st["link"]))]
            for st in kept:  # "News/Politics" (CBC), "Culture / Digital Culture": the last part
                st["kicker"] = st["kicker"].rsplit("/", 1)[-1].strip()
                if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", st["kicker"]):
                    st["kicker"] = ""  # Fox News's category is sometimes a bare id
                if urllib.parse.urlsplit(st["image"]).path in ("", "/"):  # a feed's bare image host
                    st["image"] = st["lead_image"] = ""
            if kept:
                sections.append((name, kept[:self.per_section]))
        return {"sections": sections}

    def text_blocks(self, soup):
        """The article's text elements: `body_selector`'s, else (or when it matches nothing, as on a page in
        another template) the page's main block of paragraphs."""
        blocks = soup.select(self.body_selector) if self.body_selector else []
        if not blocks and self.chunked:
            blocks = paragraph_chunks(soup)
        if not blocks:
            body, _ = main_text(copy.copy(soup))
            blocks = [body] if body is not None else []
        return blocks

    def prepare(self, block, free):
        """A copy of a text block ready for clean_html: promos inside it removed, and the class names that only
        look like ad slots taken off. That's the block's own (The Conversation's body is "inline-promos"),
        `harmless_class` tokens, and, on a page that says it is free to read, "paywall" (Condé Nast and The Indian
        Express mark every paragraph of a metered story that way)."""
        block = copy.copy(block)
        for selector in [*BODY_DROP, *SHARING, *self.body_drop]:
            for el in block.select(selector):  # inside the block only: select() doesn't match the block itself
                el.decompose()
        for a in block.select("a[href*=sub_confirmation]"):  # "Subscribe to <outlet> on YouTube"
            (a.parent if a.parent is not block and a.parent.name in ("em", "i", "strong", "b", "span") else a).decompose()
        for img in block.find_all("img"):  # icons the page itself sizes tiny (section-title glyphs, logos)
            sizes = [int(v) for v in (img.get("width"), img.get("height")) if str(v or "").isdigit()]
            if sizes and max(sizes) <= 40:
                img.decompose()
        for el in block.find_all(class_=True):
            el["class"] = [c for c in el["class"] if not ((free and c == "paywall")
                                                         or (self.harmless_class and self.harmless_class.search(c)))]
        block.attrs = {}
        return block

    def article(self, path):
        final_url, page = get_page(self, path, self.listed)
        if final_url is None:
            return page  # the outlet blocks us: its feed's summary
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, ARTICLE_TYPES)
        if str(ld.get("isAccessibleForFree")).lower() in PAID:
            self.paid.add(self.local_link(self.original(path)))
            host = urllib.parse.urlsplit(self.origin).netloc.removeprefix("www.")
            raise NotAvailable(f"This story is for {host} subscribers, so it opens there.")
        meta = {(m.get("property") or m.get("name") or "").lower(): m.get("content") for m in soup.find_all("meta")}
        junk = self.junk_text and re.compile(  # the outlet's own boilerplate as well as the usual
            "|".join(p.pattern.replace("(?i)", "") for p in (JUNK, self.junk_text)), re.I)
        free = str(ld.get("isAccessibleForFree")).lower() in FREE
        body = "".join(clean_html(self.prepare(block, free), final_url, self.local_link, junk_text=junk or JUNK)
                       for block in self.text_blocks(soup))
        if len(plain_text(body).split()) < self.min_words:  # a video, gallery, live page or a breaking-news stub
            host = urllib.parse.urlsplit(self.origin).netloc.removeprefix("www.")
            raise NotAvailable(f"There's no story text on this page to show here, so it opens on {host}.")
        section = ld.get("articleSection")
        section = plain_text(section[0] if isinstance(section, list) and section else section)
        time_el = soup.find("time", datetime=True)
        title = plain_text(ld.get("headline") or meta.get("og:title")) or plain_text(str(soup.find("h1") or ""))
        image = ld_picture(ld) or (meta.get("og:image") or "")
        body = without_lead_picture(without_repeated_captions(without_title_heading(body, title)), image)
        return {
            "title": title,
            "dek": dek_unless_repeated(plain_text(ld.get("description") or meta.get("og:description")), body),
            "byline": ld_people(ld) or plain_text(meta.get("author")),
            "published": parse_time(ld.get("datePublished") or meta.get("article:published_time")
                                    or (time_el["datetime"] if time_el else None)),
            "image": image,
            "caption": "",
            "body": body,
            "source": final_url,
            "kicker": "" if section.lower().startswith(("http://", "https://")) else section,  # New Atlas's is a URL
            "related": [],
        }
