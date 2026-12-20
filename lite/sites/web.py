"""The general reader: articles on sites without an outlet of their own, reached only through /go/<url> (for
example the occasional publisher in Classic Finance's news). It isn't listed anywhere and has no front page.

An article is the page's schema.org data (headline, author, date, picture) plus its main text: the block of
paragraphs with the most words. Pages marked as not free to read (isAccessibleForFree: false) are not shown;
they link to the original. It only fetches public web addresses, so a link can't point it at the home network.

MSN's pages are empty until their own script fetches the story, so its articles and slideshows (often shared from
the phone) are read from the same address that script uses (msn_story).
"""

import gzip
import html
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from bs4 import BeautifulSoup

from lite.core import UA, NotAnArticle, NotAvailable, Site, UpstreamBusy, clean_html, ld_json, parse_time, plain_text

ARTICLE_TYPES = {"NewsArticle", "Article", "BlogPosting", "ReportageNewsArticle", "AnalysisNewsArticle",
                 "OpinionNewsArticle", "TechArticle", "Report", "WebPage"}
HOST = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+")
CANDIDATES = ("[itemprop=articleBody], article, #article-body, .article-body, .article-content, .entry-content, "
              ".post-content, .story-body, .body-copy, .article__body, .content-body, main")
CHROME = ["nav", "aside", "footer", "header", "form", "[role=navigation]", "[role=complementary]"]
BODY_DROP = ["[class*=related]", "[class*=newsletter]", "[class*=subscribe]", "[class*=share]", "[class*=social]",
             "[class*=promo]", "[class*=author-bio]", "[class*=comments]"]


# MSN: /en-us/news/other/<slug>/ar-AA2jZwNV; ar = article, ss = slideshow, vi = video (vp, an older kind)
MSN_PATH = re.compile(r"/(?:www\.)?msn\.com/(?:([a-z]{2}-[a-z]{2})/)?(?:[^/]+/)*(ar|ss|vi|vp)-([A-Za-z0-9]+)/?")
MSN_DATA = "https://assets.msn.com/content/view/v2/Detail"
MSN_JUNK = re.compile(r"(?i)^(?:never miss a story|sign up for|click here & follow us|more from |read more:|related:)")


def public_host(host):
    """True when every address `host` resolves to is on the public internet."""
    if not host or not HOST.fullmatch(host):
        return False
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)}
    except OSError:
        return False
    return bool(addresses) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses)


class _PublicOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme not in ("http", "https") or parts.port not in (None, 80, 443) or not public_host(parts.hostname):
            raise urllib.error.HTTPError(newurl, 403, "redirect to a non-public address", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def main_text(soup):
    """The element holding the article's paragraphs: of the usual containers and every paragraph's parent,
    the one whose own paragraphs have the most words."""
    for selector in CHROME:
        for el in soup.select(selector):
            el.decompose()

    def words(el):
        return sum(len(p.get_text(" ", strip=True).split()) for p in el.find_all("p", recursive=True)
                   if len(p.get_text(strip=True)) > 30)
    candidates = list(soup.select(CANDIDATES)) + list({id(p.parent): p.parent for p in soup.find_all("p")}.values())
    scored = [(words(el), el) for el in candidates if el is not None]
    if not scored:
        return None, 0
    best_words = max(w for w, _ in scored)
    # Prefer the smallest element that holds (nearly) all of the best text, not a wrapper around the whole page.
    best = min((el for w, el in scored if w >= best_words * 0.9), key=lambda el: len(str(el)))
    return best, best_words


def msn_body(d):
    """An MSN story's HTML with its pictures put in: the text only names them (data-document-id), and a slideshow
    is a list of slides, each with a title, a picture and some text."""
    esc = html.escape

    def figure(image, text=""):
        if not (image or {}).get("url"):
            return ""
        caption = plain_text(image.get("caption"))
        if not caption or text:  # a slide's caption is its text again
            caption = plain_text(image.get("attribution"))
        return (f'<figure><img src="{esc(image["url"])}" alt="{esc(plain_text(image.get("title")))}">'
                + (f"<figcaption>{esc(caption)}</figcaption>" if caption else "") + "</figure>")
    def slide(s):
        title, text = plain_text(s.get("title")), s.get("body") or ""
        head = f"<h2>{esc(title)}</h2>" if title and title.lower() != plain_text(d.get("title")).lower() else ""
        return head + figure(s.get("image"), text) + text
    images = {i.get("cmsId"): i for i in d.get("imageResources") or []}
    soup = BeautifulSoup("".join(map(slide, d["slides"])) if d.get("slides") else d.get("body") or "", "lxml")
    for link in soup.select('a[href*="msn.com/"][href*="/channel/"]'):  # "Follow us on MSN for more"
        (link.find_parent("p") or link).decompose()
    for img in soup.select("img[data-document-id]"):
        img.replace_with(BeautifulSoup(figure(images.get(img["data-document-id"])), "html.parser"))
    first = soup.find("p", string=True)  # the text often opens with the summary, which is shown above it
    if first is not None and plain_text(first.get_text()) == plain_text(d.get("abstract")):
        first.decompose()
    return str(soup.body or soup)


class Web(Site):
    key = "web"
    slug = "web"
    name = "the original site"
    brand = "Reader"
    tagline = ""
    accent = "#2f3b52"
    origin = ""
    hidden = True
    #: set by the server: the reader link for URLs a listed outlet handles (for links inside these articles)
    outlet_link = staticmethod(lambda url: None)

    def __init__(self):
        super().__init__()
        self.opener = urllib.request.build_opener(_PublicOnlyRedirects())

    def read_path(self, url):
        parts = urllib.parse.urlsplit(url or "")
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("http", "https") or parts.port not in (None, 80, 443) or not HOST.fullmatch(host):
            return None
        path = parts.path or "/"
        return f"/{host}{path}" if len(path) > 1 else None

    def original(self, source_path):
        return "https:/" + source_path  # source paths are /<host>/<path>

    def front(self):
        return {"sections": []}

    def fetch(self, url):
        self.fetcher._spend()  # the same per-minute budget as any outlet
        request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml",
                                                       "Accept-Encoding": "gzip", "Accept-Language": "en-US,en;q=0.9"})
        with self.opener.open(request, timeout=20) as r:
            data = r.read(5_000_000)
            if r.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
            if "html" not in (r.headers.get("Content-Type") or "html"):
                raise NotAnArticle(url)
            return r.geturl(), data.decode(r.headers.get_content_charset() or "utf-8", errors="replace")

    def msn_story(self, path, locale, kind, story_id):
        if kind in ("vi", "vp"):
            raise NotAvailable("This is an MSN video, so it opens on MSN.")
        try:
            d = self.fetcher.json(f"{MSN_DATA}/{locale or 'en-us'}/{story_id}")
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 429):
                raise NotAvailable("msn.com doesn't let readers like this one open its pages.") from exc
            raise
        if d.get("type") == "video":
            raise NotAvailable("This is an MSN video, so it opens on MSN.")
        body = clean_html(msn_body(d), "https://www.msn.com/", lambda u: Web.outlet_link(u), junk_text=MSN_JUNK)
        if len(plain_text(body).split()) < 40:
            raise NotAnArticle(path)
        lead = BeautifulSoup(body, "lxml").find("img")
        return {
            "title": plain_text(d.get("title")),
            "dek": plain_text(d.get("abstract")),
            "byline": ", ".join(plain_text(a.get("name")) for a in d.get("authors") or [] if a.get("name")),
            "published": parse_time(d.get("publishedDateTime")),
            "image": lead["src"] if lead is not None else "",
            "caption": "",
            "body": body,
            "source": self.original(path),
            "kicker": " · ".join(filter(None, [plain_text((d.get("provider") or {}).get("name")), "MSN"])),
            "related": [],
        }

    def article(self, path):
        msn = MSN_PATH.fullmatch(path)
        if msn:
            return self.msn_story(path, *msn.groups())
        host, _, rest = path.lstrip("/").partition("/")
        if not public_host(host):
            raise NotAvailable("News Lite only opens public web addresses.")
        url = f"https://{host}/{rest}"
        try:
            final_url, page = self.fetch(url)
        except UpstreamBusy:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 429):
                raise NotAvailable(f"{host.removeprefix('www.')} doesn't let readers like this one open its pages.") from exc
            raise
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, ARTICLE_TYPES)
        if str(ld.get("isAccessibleForFree")).lower() == "false":
            site = host.removeprefix("www.")
            raise NotAvailable(f"This {site} story is for subscribers, so it opens on {site}.")
        meta = {(m.get("property") or m.get("name") or "").lower(): m.get("content") for m in soup.find_all("meta")}
        title = plain_text(ld.get("headline") or meta.get("og:title")) or plain_text(str(soup.find("h1") or ""))
        body, words = main_text(soup)
        if body is None or words < 120:
            raise NotAnArticle(path)
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image") or meta.get("og:image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        site_name = plain_text(meta.get("og:site_name")) or host.removeprefix("www.")
        same_site = lambda u: (Web.outlet_link(u) or (self.local_link(u)
                               if urllib.parse.urlsplit(urllib.parse.urljoin(final_url, u)).hostname == host else None))
        return {
            "title": title,
            "dek": plain_text(ld.get("description") or meta.get("og:description")),
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name"))
                      or plain_text(meta.get("author")),
            "published": parse_time(ld.get("datePublished") or meta.get("article:published_time")),
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": clean_html(body, final_url, same_site, drop=BODY_DROP),
            "source": final_url,
            "kicker": site_name,
            "related": [],
        }
