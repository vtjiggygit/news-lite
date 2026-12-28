"""Times of India (US edition). A port of TOI Lite: the front page and search come from the JSON TOI
embeds or serves, and article bodies are rebuilt by a TOI-specific parser that drops the ad slots, polls,
video plugs and promo paragraphs TOI splices into its text.

When TOI's Akamai refuses our server's story requests (403 to every story page from 2026-12-27; the front page
still loads), a story shows what TOI itself published about it: the front page's headline, picture and summary
and its RSS feeds' summary, byline and time, with the full story linked on TOI.
"""

import html
import json
import re
import time
import urllib.error
import urllib.parse
from html.parser import HTMLParser

from lite.core import NotAvailable, Site, format_time, parse_time, plain_text, story
from lite.sites.feeds import feed_items

TOI = "https://timesofindia.indiatimes.com"
TOI_HOST = "timesofindia.indiatimes.com"
HOME_URL = TOI + "/us"
SEARCH_API = "https://toifeeds.indiatimes.com/treact/feeds/toi/web/show/topic"
SEARCH_PAGE_SIZE = 20
# TOI's RSS feeds (top stories and the main sections), read only while its story pages refuse us
RSS_FEEDS = [TOI + "/rssfeedstopstories.cms"] + [f"{TOI}/rssfeeds/{n}.cms" for n in (
    "296589292", "30359486", "-2128936835", "1898055", "66949542", "4719148", "1081479906")]
RSS_TTL = 600
# Homepage sections to hide entirely, and widget types that are never news (ads, video/promo carousels,
# polls, keyword chips). Photo galleries and videos aren't rendered either.
SKIP_SECTIONS = {"Spotlight", "Abound", "Poll", "WILLO TV"}
SKIP_SECTION_TYPES = {"ad", "keywords", "bannerslider", "mobile_carousel", "poll"}
STORY_TYPES = {"news", "liveblog"}
# Every segment starts with a letter/digit/_/-, which rules out empty, "." and ".." segments.
READABLE_PATH = re.compile(r"(?:/[A-Za-z0-9_\-][A-Za-z0-9_\-.]*)+/(?:articleshow|liveblog)/\d+\.cms")
# TOI+ stories are paywalled (only a teaser is public), so they're left out.
PAYWALLED_PATH = re.compile(r"^/toi-plus/")
# TOI's own story lists under an article. The other lists there ("Hot Picks" topic chips, trending and
# viral carousels, galleries) are left out on purpose.
RELATED_TITLE = re.compile(r"(?:More from|Featured [Ii]n) [A-Za-z][\w &'.-]{1,40}")
RELATED_PER_BLOCK = 8
# Comment-section prompts TOI appends to a story's last paragraph; the reader has no comments.
ENGAGEMENT_PROMPT = re.compile(r"\s*What do you think (?:of|about) (?:this|the) (?:story|news|article)\?"
                               r"(?:\s*Share your (?:thoughts|views)[^<.?!]*[.?!])?", re.I)


# JavaScript's `undefined` as a value ("callback":undefined), which isn't JSON.
JS_UNDEFINED = re.compile(r"(?<=[:,\[])\s*undefined(?=\s*[,}\]])")


def app_state(page):
    """TOI pages embed their data as `window.App={...}`; pull out the `state` object."""
    i = page.find("window.App=")
    if i < 0:
        return {}
    start = i + len("window.App=")
    try:
        obj, _ = json.JSONDecoder().raw_decode(page, start)
    except json.JSONDecodeError:
        # Since 2026-11 TOI's ad settings in it carry `undefined` values; read those as null.
        obj, _ = json.JSONDecoder().raw_decode(JS_UNDEFINED.sub("null", page[start:]))
    return obj.get("state") or {}


def thumb_url(image_id, image_size="", width=240):
    if not image_id:
        return ""
    url = f"https://static.toiimg.com/thumb/{image_id}.jpg?photoid={image_id}&width={width}&resizemode=4"
    return url + (f"&imgsize={image_size}" if image_size else "")


def iter_stories(items):
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("tn") in STORY_TYPES and item.get("hl") and item.get("wu"):
            yield item
        elif isinstance(item.get("items"), list):  # sliders / grouped widgets
            yield from iter_stories(item["items"])


def search_title(hl, query):
    """TOI lowercases the matched words it wraps in <i class="tbold">; undo that as best we can."""
    typed = {w.lower(): w for w in query.split()}
    hl = re.sub(r"<i\b[^>]*>(.*?)</i>", lambda m: typed.get(m.group(1).lower(), m.group(1)), str(hl or ""))
    title = plain_text(hl)
    return title[:1].upper() + title[1:]


# --------------------------------------------------------------------------- article body sanitizer

AD_TOKEN = re.compile(
    r"^(?:ad|ads|adinv|adcontainer|clsplaceholder)$"
    r"|^(?:custom_ad|div-gpt-ad|gpt-ad|taboola|wdt-taboola|colombia|dfp|affil|outbrain|sponsor|promo|newsletter)"
    r"|pollwrapper|poll_|polllisting|vdo_embed|video_embed",  # in-article polls and video plugs
    re.I)
DROP_TAGS = {"script", "style", "noscript", "iframe", "video-embed", "svg", "button", "form", "input",
             "select", "textarea", "object", "embed", "template", "video", "audio", "canvas", "header",
             "footer", "nav", "aside", "picture"}
VOID_TAGS = {"br", "img", "hr", "meta", "link", "input", "source", "wbr", "area", "col", "embed",
             "param", "track", "base"}
BLOCK_TAGS = {"h1": "h2", "h2": "h2", "h3": "h3", "h4": "h3", "h5": "h3", "h6": "h3", "ul": "ul",
              "ol": "ol", "li": "li", "blockquote": "blockquote", "figure": "figure",
              "figcaption": "figcaption", "table": "table", "thead": "thead", "tbody": "tbody",
              "tr": "tr", "td": "td", "th": "th", "pre": "pre"}
INLINE_TAGS = {"strong": "strong", "b": "strong", "em": "em", "i": "em", "u": "u", "sub": "sub",
               "sup": "sup", "code": "code", "a": "a"}
PLACEHOLDER_IMG = re.compile(r"47529300|/photo/\d+\.cms$|^data:")
# Boilerplate TOI splices into article text: comment prompts, app/newsletter plugs, SEO link lists.
JUNK_PARAGRAPH = re.compile(
    r"^(?:join conversation|share your thoughts in the comments|be respectful\b|you can also check\b"
    r"|also check\b|also read\b|read also\b|stay updated with\b|get the latest\b|download the toi app"
    r"|follow us\b|read more\b|click here\b"
    r"|(?:id@\S*\s*)?caption not available)", re.I)  # fallback text of Instagram embeds that never load
PROMO_LINK = re.compile(r"sng\.link|app\.link|[?&](?:amp;)?utm_", re.I)
SITE_LINK = re.compile(r"^(?:/toi/read/|https?://[^/]*indiatimes\.com)")
# Links into TOI pages we don't render (topics, videos, polls): keep the words, drop the link.
UNREADABLE_SITE_LINK = re.compile(r'<a href="https?://[^/"]*indiatimes\.com[^"]*"[^>]*>(.*?)</a>', re.S)


def is_junk_paragraph(fragment):
    text = html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()
    if JUNK_PARAGRAPH.match(text):
        return True
    hrefs = re.findall(r'href="([^"]*)"', fragment)
    if any(PROMO_LINK.search(h) for h in hrefs):
        return True
    unlinked = re.sub(r"<[^>]+>|[\s|·,:]", "", re.sub(r"<a\b.*?</a>", "", fragment, flags=re.S))
    if unlinked:
        return False
    # nothing but links: an SEO link list ("Gold Rate | Silver Rate | ...") or a "Watch"/related-story plug
    return len(hrefs) >= 3 or (bool(hrefs) and all(SITE_LINK.match(h) for h in hrefs))


FIGURE_THEN_PARAGRAPH = re.compile(r'<figure>(<img [^>]*alt="([^"]*)"[^>]*>)</figure><p>(.*?)</p>', re.S)


def attach_caption(m):
    """TOI prints each photo's caption as a separate block repeating the alt text; make it a real caption."""
    img, alt, para = m.groups()
    if plain_text(alt) and plain_text(alt) == plain_text(para):
        return f"<figure>{img}<figcaption>{para}</figcaption></figure>"
    return m.group(0)


def is_junk(attrs):
    for name in ("id", "class"):
        for token in (attrs.get(name) or "").split():
            if AD_TOKEN.search(token):
                return True
    return False


class BodyExtractor(HTMLParser):
    """Walks TOI's `data-articlebody` container and rebuilds it with a small tag whitelist.

    TOI lays text out as sibling <span>s separated by <br>/<div class="br"> markers with ad slots
    interleaved; this turns that into clean <p> paragraphs and drops everything else.
    """

    def __init__(self, link_fn):
        super().__init__(convert_charrefs=True)
        self.link_fn = link_fn  # URL -> our reader path, or None
        self.stack = None      # open tags inside the body: (tag, action, output_tag)
        self.done = False
        self.skipping = 0      # >0 while inside a dropped subtree
        self.blocks = 0        # open whitelisted block elements
        self.out = []          # finished html
        self.para = []         # current top-level paragraph
        self.open_inline = []  # inline start tags open in the current paragraph

    # -- output helpers
    def emit(self, piece):
        (self.para if self.blocks == 0 else self.out).append(piece)

    def flush(self):
        if self.blocks:
            return
        closes = "".join(f"</{re.match(r'<(\w+)', t).group(1)}>" for t in reversed(self.open_inline))
        text = "".join(self.para).strip() + closes
        if re.search(r"\w", re.sub(r"<[^>]+>", "", text)) and not is_junk_paragraph(text):
            self.out.append(f"<p>{text}</p>")
        self.para = list(self.open_inline)  # carry open formatting into the next paragraph

    def image(self, attrs):
        src = attrs.get("data-src") or attrs.get("data-original") or attrs.get("src") or ""
        src = urllib.parse.urljoin(TOI + "/", src)
        if not src.startswith(("http://", "https://")) or PLACEHOLDER_IMG.search(src):
            return
        alt = html.escape(plain_text(attrs.get("alt")))
        tag = f'<img src="{html.escape(src)}" alt="{alt}" loading="lazy">'
        if self.blocks:
            self.out.append(tag)
        else:
            self.flush()
            self.out.append(f"<figure>{tag}</figure>")

    # -- parser callbacks
    def handle_starttag(self, tag, attr_list):
        attrs = {k: v or "" for k, v in attr_list}
        if self.stack is None:
            if tag == "div" and attrs.get("data-articlebody") == "1" and not self.done:
                self.stack = [(tag, "root", None)]
            return
        classes = attrs.get("class", "").split()
        void = tag in VOID_TAGS

        if self.skipping:
            if not void:
                self.stack.append((tag, "skip", None))
                self.skipping += 1
            return
        if tag in DROP_TAGS or is_junk(attrs):
            if not void:
                self.stack.append((tag, "skip", None))
                self.skipping += 1
            return
        if tag == "img":
            self.image(attrs)
            return
        if tag == "br" or tag == "hr":
            if self.blocks:
                self.out.append("<br>")
            else:
                self.flush()
            return
        if void:
            return

        if tag in BLOCK_TAGS:
            out_tag = BLOCK_TAGS[tag]
            self.flush()
            attr = ""
            if out_tag in ("td", "th"):
                for span in ("colspan", "rowspan"):
                    if attrs.get(span, "").isdigit():
                        attr += f' {span}="{attrs[span]}"'
            self.out.append(f"<{out_tag}{attr}>")
            self.blocks += 1
            self.stack.append((tag, "block", out_tag))
        elif tag in INLINE_TAGS or (tag == "span" and "strong" in classes):
            out_tag = INLINE_TAGS.get(tag, "strong")
            start = f"<{out_tag}>"
            if out_tag == "a":
                href = attrs.get("href", "")
                link = self.link_fn(href)
                if link:
                    start = f'<a href="{html.escape(link)}">'
                else:
                    absolute = urllib.parse.urljoin(TOI + "/", href)
                    if not absolute.startswith(("http://", "https://")):
                        self.stack.append((tag, "transparent", None))  # drop javascript: etc.
                        return
                    start = f'<a href="{html.escape(absolute)}" target="_blank" rel="noopener noreferrer">'
            self.emit(start)
            if not self.blocks:
                self.open_inline.append(start)
            self.stack.append((tag, "inline", out_tag))
        elif tag in ("div", "p", "section", "article"):
            self.flush()  # these always start a new paragraph (TOI uses <div class="br"> as a break)
            self.stack.append((tag, "break", None))
        else:
            self.stack.append((tag, "transparent", None))

    def handle_startendtag(self, tag, attr_list):
        self.handle_starttag(tag, attr_list)
        if tag not in VOID_TAGS and self.stack and self.stack[-1][0] == tag:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.stack is None or tag in VOID_TAGS:
            return
        if not any(t == tag for t, _, _ in self.stack):
            return  # stray end tag
        while self.stack:
            open_tag, action, out_tag = self.stack.pop()
            self.close(action, out_tag)
            if open_tag == tag:
                break
        if not self.stack:
            self.stack = None
            self.done = True

    def close(self, action, out_tag):
        if action == "skip":
            self.skipping -= 1
        elif action == "block":
            self.out.append(f"</{out_tag}>")
            self.blocks -= 1
        elif action == "inline":
            self.emit(f"</{out_tag}>")
            if not self.blocks and self.open_inline:
                self.open_inline.pop()
        elif action in ("break", "root"):
            self.flush()

    def handle_data(self, data):
        if self.stack is not None and not self.skipping:
            self.emit(html.escape(data, quote=False))

    def result(self):
        while self.stack:
            self.close(*self.stack.pop()[1:])
        self.open_inline = []
        self.flush()
        body = UNREADABLE_SITE_LINK.sub(r"\1", "".join(self.out))
        body = FIGURE_THEN_PARAGRAPH.sub(attach_caption, body)
        # drop elements left empty after ads were stripped, e.g. <figure></figure>
        empty = re.compile(r"<(figure|figcaption|blockquote|li|ul|ol|h2|h3|strong|em|a)\b[^>]*>\s*</\1>")
        while True:
            body, n = empty.subn("", body)
            if not n:
                return body


# --------------------------------------------------------------------------- articles

def ld_json(page, types):
    """First schema.org object of one of `types` from the page's ld+json blocks."""
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', page, re.S):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        for obj in data if isinstance(data, list) else [data]:
            if isinstance(obj, dict) and obj.get("@type") in types:
                return obj
    return {}


def text_to_paragraphs(text):
    text = re.sub(r"(?i)<br\s*/?>|</p>", "\n", text or "")
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    return "".join(f"<p>{html.escape(p)}</p>" for p in paras if not is_junk_paragraph(html.escape(p)))


def liveblog_body(updates):
    parts = []
    for u in updates:
        if not isinstance(u, dict):
            continue
        when = format_time(parse_time(u.get("datePublished")), "%I:%M %p").lstrip("0")
        head = html.escape(plain_text(u.get("headline")))
        parts.append(f'<section class="update"><div class="when">{when}</div>'
                     f'{f"<h3>{head}</h3>" if head else ""}{text_to_paragraphs(u.get("articleBody"))}</section>')
    return "".join(parts)


def section_label(path):
    parts = [p for p in path.split("/") if p][:-3]  # drop slug/articleshow/id
    return " › ".join(p.upper() if len(p) <= 3 else p.replace("-", " ").title() for p in parts[:2])


class RelatedExtractor(HTMLParser):
    """Collects the links listed under each related-stories title.

    TOI's class names are scrambled on every build, so the lists are found by their visible titles:
    links are gathered after a matching title until the next text outside a link (the next widget).
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []        # [(title, [(href, text, image)])]
        self.collecting = False
        self.link = None        # [href, text pieces, image] while inside an <a>
        self.in_script = False

    def handle_starttag(self, tag, attr_list):
        attrs = dict(attr_list)
        if tag in ("script", "style"):
            self.in_script = True
        elif tag == "a" and self.collecting:
            self.link = [attrs.get("href") or "", [], ""]
        elif tag == "img" and self.link is not None:
            self.link[2] = attrs.get("data-src") or attrs.get("src") or ""
            if attrs.get("alt"):
                self.link[1].append(attrs["alt"])

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.in_script = False
        elif tag == "a" and self.link is not None:
            self.blocks[-1][1].append(self.link)
            self.link = None

    def handle_data(self, data):
        text = data.strip()
        if not text or self.in_script:
            return
        if self.link is not None:
            self.link[1].append(text)
        elif RELATED_TITLE.fullmatch(text):
            self.blocks.append((text, []))
            self.collecting = True
        else:
            self.collecting = False


def byline_case(name):
    """TOI's feeds give bylines in capitals ("IP SINGH", "TOI TECH DESK"): "IP Singh", "TOI Tech Desk"."""
    if not name.isupper():
        return name
    return " ".join(w if len(w) <= 2 or w == "TOI" else w.capitalize() for w in name.split())


def story_id(path):
    """TOI's id for a story ("137096085" in /…/articleshow/137096085.cms)."""
    m = re.search(r"/(\d+)\.cms$", path)
    return m.group(1) if m else path


class TimesOfIndia(Site):
    key = "toi"
    slug = "toi"
    name = "Times of India"
    brand = "TOI"
    tagline = "US edition"
    accent = "#c1121f"
    origin = TOI
    group = "News"

    def __init__(self):
        super().__init__()
        self.listed = {}     # our link -> the front page's headline, summary and picture (for blocked())
        self.rss = {}        # story id -> its RSS item
        self.rss_loaded = 0

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(TOI + "/", url or ""))
        if (parts.netloc == TOI_HOST and READABLE_PATH.fullmatch(parts.path)
                and not PAYWALLED_PATH.match(parts.path)):
            return parts.path
        return None

    # -- front page
    def front(self):
        _, page = self.fetcher.get(HOME_URL)
        sections = {}  # name -> stories, in page order
        seen = set()
        current = None
        for sec in app_state(page)["homepage_us"]["data"]["sections"]:
            name = (sec.get("name") or "").strip()
            if sec.get("tn") in SKIP_SECTION_TYPES or re.fullmatch(r"mrec\d*", name):
                continue
            if name:
                current = name
            if not current or current in SKIP_SECTIONS:
                continue  # unnamed widgets are merged into the section above them
            bucket = sections.setdefault(current, [])
            for item in iter_stories(sec.get("items") or []):
                link = self.local_link(item["wu"])
                key = item.get("id") or item["wu"]
                if not link or key in seen or not plain_text(item["hl"]):
                    continue
                seen.add(key)
                st = story(item["hl"], link, image=thumb_url(item.get("imageid"), item.get("imagesize")),
                           summary=item.get("syn"), live=item.get("tn") == "liveblog")
                st["lead_image"] = thumb_url(item.get("imageid"), item.get("imagesize"), 720)
                self.listed[link] = {"title": st["title"], "summary": st["summary"], "image": st["lead_image"]}
                bucket.append(st)
        return {"sections": [(n, s) for n, s in sections.items() if s]}

    # -- search
    def search(self, query, page):
        """One page of TOI's article search (the JSON feed behind its /topic/<query> pages)."""
        params = urllib.parse.urlencode({"path": f"/topic/{query}/news", "row": SEARCH_PAGE_SIZE, "curpg": page},
                                        quote_via=urllib.parse.quote, safe="/")
        data = (self.fetcher.json(f"{SEARCH_API}?{params}") or {}).get("contentsData") or {}
        items = [i for i in data.get("items") or [] if isinstance(i, dict)]
        stories = []
        for item in items:
            link = self.local_link(item.get("wu"))
            title = search_title(item.get("hl"), query)
            if link and title:
                stories.append(story(title, link, image=thumb_url(item.get("imageid"), item.get("imagesize")),
                                     published=parse_time(item.get("dl")), live=item.get("tn") == "liveblog"))
        # TOI returns a full page while more results exist
        more = len(items) >= SEARCH_PAGE_SIZE and page * SEARCH_PAGE_SIZE < int(data.get("totalcount") or 0)
        return {"stories": stories, "more": more}

    # -- article page
    def rss_items(self):
        """{story id: RSS item} from TOI's feeds, reloaded at most every RSS_TTL seconds."""
        if time.time() - self.rss_loaded > RSS_TTL:
            for url in RSS_FEEDS:
                try:
                    items = feed_items(self.fetcher.get(url, accept="application/rss+xml, */*")[1])
                except Exception:
                    continue
                for item in items:
                    path = self.read_path(item["link"])
                    if path:
                        self.rss[story_id(path)] = item
            self.rss_loaded = time.time()
        return self.rss

    def blocked(self, path):
        """The story's page while TOI refuses ours: what TOI published about it elsewhere, and a link to it."""
        listed = self.listed.get(self.local_link(TOI + path)) or {}
        try:
            item = self.rss_items().get(story_id(path)) or {}
        except Exception:
            item = {}
        title = listed.get("title") or item.get("title")
        if not title:
            raise NotAvailable("Times of India isn't letting News Lite read its stories right now, so this one opens there.")
        summary = item.get("summary") or listed.get("summary") or ""
        author = item.get("author") or ""
        note = ("Times of India isn't letting News Lite read its stories right now, so this is "
                + ("TOI's summary" if summary else "only the headline") + ". The full story is on its site.")
        return {
            "title": title,
            "dek": "",
            "byline": byline_case(author),
            "published": item.get("published"),
            "image": listed.get("image") or item.get("image") or "",
            "caption": "",
            "body": (f"<p>{html.escape(summary)}</p>" if summary else "") + f"<p><em>{html.escape(note)}</em></p>",
            "source": TOI + path,
            "kicker": "",
            "related": [],
            "refused": True,  # the page leads with ways to read it in full (render_article)
        }

    def article(self, path):
        try:
            final_url, page = self.fetcher.get(TOI + path)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):  # Akamai's "Access Denied"
                return self.blocked(path)
            raise
        ld = ld_json(page, {"LiveBlogPosting"}) if "/liveblog/" in path else {}
        if ld.get("liveBlogUpdate"):
            body = liveblog_body(ld["liveBlogUpdate"])
            ld.pop("image", None)  # live blogs only carry a generic "LIVE" graphic
        else:
            ld = ld_json(page, {"NewsArticle", "Article"})
            extractor = BodyExtractor(self.local_link)
            extractor.feed(page)
            body = ENGAGEMENT_PROMPT.sub("", extractor.result())
            if len(re.sub(r"<[^>]+>", "", body)) < 200:  # layout we don't recognise: fall back to plain text
                body = text_to_paragraphs(ld.get("articleBody")) or body

        title = plain_text(ld.get("headline"))
        if not title:
            m = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
            title = plain_text(m.group(1)) if m else "Article"
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = (image.get("url") or image.get("contentUrl")) if isinstance(image, dict) else image
        if not isinstance(image, str) or not image.startswith("https://") or image.split("?")[0] in body[:600]:
            image = ""  # also skipped when the body already opens with it
        return {
            "title": title,
            "dek": "",
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")),
            "published": parse_time(ld.get("datePublished")),
            "image": image,
            "caption": "",
            "body": body,
            "source": final_url,
            "kicker": section_label(path),
            "related": self.related(page, path),
        }

    def related(self, page, path):
        """[(title, [story])] for TOI's "More from…" / "Featured In…" lists, minus the article itself."""
        extractor = RelatedExtractor()
        extractor.feed(page)
        seen = {re.search(r"/(\d+)\.cms$", path).group(1)}
        merged = {}
        for title, links in extractor.blocks:
            # some titles carry the raw URL slug: "More from Asian-games-2026" -> "More from Asian Games 2026"
            lead, _, where = title.partition(" ")[2].partition(" ")
            if "-" in where and " " not in where:
                title = f"{title.split(' ')[0]} {lead} {where.replace('-', ' ').title()}"
            stories = merged.setdefault(title, [])
            for href, pieces, image in links:
                link = self.local_link(href)
                story_id = re.search(r"/(\d+)\.cms$", link or "")
                # the image alt usually repeats the headline, so take the longest text as the title
                text = max((plain_text(p) for p in pieces), key=len, default="")
                if not link or not text or story_id.group(1) in seen or len(stories) >= RELATED_PER_BLOCK:
                    continue
                seen.add(story_id.group(1))
                stories.append(story(text, link, live="/liveblog/" in link,
                                     image=image if image.startswith("https://") and "47529300" not in image else ""))
        return [(title, stories) for title, stories in merged.items() if stories]
