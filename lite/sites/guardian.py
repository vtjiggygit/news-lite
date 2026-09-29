"""The Guardian (US edition), read through the JSON versions of its own pages (append .json?dcr=true)."""

import html
import re
import urllib.parse

from lite.core import NotAnArticle, Site, clean_html, format_time, parse_time, plain_text, story

ORIGIN = "https://www.theguardian.com"
ONWARD = "https://api.nextgen.guardianapps.co.uk"
# Front-page sections that aren't news: product shopping ("The Filter"), sign-up and call-out promos.
SKIP_SECTIONS = {"The Filter", "Filter favorites", "Newsletters", "Take part", "Secure Messaging", "In pictures"}
ARTICLE_PATH = re.compile(r"(?:/[a-z0-9-]+)+/\d{4}/[a-z]{3}/\d{2}/[a-z0-9-]+")
NOT_ARTICLE = re.compile(r"/(?:video|gallery|audio|picture|ng-interactive|interactive|crosswords)/")
# Block types that are just text/markup we keep; everything else (video, embeds, shopping products,
# inline "Related:" plugs, pull quotes that repeat the text) is left out.
HTML_BLOCKS = {"TextBlockElement", "SubheadingBlockElement", "BlockquoteBlockElement", "TableBlockElement"}
RELATED_LIMIT = 8


class Guardian(Site):
    key = "guardian"
    slug = "guardian"
    tagline = "US edition"
    name = "The Guardian"
    brand = "Guardian"
    accent = "#052962"
    origin = ORIGIN
    group = "News"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if (parts.netloc in ("www.theguardian.com", "theguardian.com") and ARTICLE_PATH.fullmatch(parts.path)
                and not NOT_ARTICLE.search(parts.path + "/")):
            return parts.path
        return None

    # -- front page
    def front(self):
        data = self.fetcher.json(ORIGIN + "/us.json?dcr=true")
        sections, seen = [], set()
        for collection in data["pressedPage"]["collections"]:
            name = (collection.get("displayName") or "").strip()
            if not name or name in SKIP_SECTIONS:
                continue
            stories = []
            for card in collection.get("curated", []) + collection.get("backfill", []):
                st = self.card_story(card)
                if st and st["link"] not in seen:
                    seen.add(st["link"])
                    stories.append(st)
            if stories:
                sections.append((name, stories))
        return {"sections": sections}

    def card_story(self, card):
        props = card.get("properties") or {}
        content = props.get("maybeContent") or {}
        meta = content.get("metadata") or {}
        if meta.get("type") not in ("Article", "LiveBlog"):
            return None
        header = card.get("header") or {}
        link = self.local_link(header.get("url") or meta.get("webUrl"))
        if not link:
            return None
        kicker_item = ((header.get("kicker") or {}).get("item") or {})
        kicker = kicker_item.get("body") or (kicker_item.get("properties") or {}).get("kickerText") or ""
        info = card.get("card") or {}
        return story(header.get("headline") or props.get("webTitle"), link,
                     image=(content.get("trail") or {}).get("thumbnailPath") or "",
                     summary=info.get("trailText"),
                     published=parse_time(info.get("webPublicationDateOption")),
                     live=bool(props.get("isLiveBlog")), kicker=kicker)

    # -- article page
    def article(self, path):
        data = self.fetcher.json(f"{ORIGIN}{path}.json?dcr=true")
        kind = data.get("contentType")
        if kind not in ("Article", "LiveBlog"):
            raise NotAnArticle(kind)
        image, caption = "", ""
        for element in data.get("mainMediaElements") or []:
            if element.get("_type", "").endswith("ImageBlockElement"):
                image, caption = self.image(element)
                break
        blocks = data.get("blocks") or []
        if kind == "LiveBlog":
            body = "".join(self.live_update(b) for b in blocks)
        else:
            body = self.clean("".join(self.element_html(e) for b in blocks for e in b.get("elements", [])))
        return {
            "title": plain_text(data.get("headline") or data.get("webTitle")),
            # the standfirst sometimes carries a "Sign up for our newsletter" bullet; the cleaner drops it
            "dek": plain_text(self.clean(data.get("standfirst") or "")),
            "byline": plain_text(data.get("byline")),
            "published": parse_time(data.get("webPublicationDate")),
            "image": image,
            "caption": caption,
            "body": body,
            "source": ORIGIN + path,
            "kicker": plain_text(data.get("sectionLabel")),
            "related": self.related(path, data),
        }

    def clean(self, fragment):
        return clean_html(fragment, ORIGIN, self.local_link)

    def element_html(self, element):
        kind = element.get("_type", "").rsplit(".", 1)[-1]
        if kind in HTML_BLOCKS:
            return element.get("html") or ""
        if kind == "ImageBlockElement":
            src, caption = self.image(element)
            if src:
                cap = f"<figcaption>{html.escape(caption)}</figcaption>" if caption else ""
                return f'<figure><img src="{html.escape(src)}" alt="">{cap}</figure>'
        if kind == "DividerBlockElement":
            return "<hr>"
        return ""

    def image(self, element):
        """A ~700px rendition of an image block, plus its caption and credit."""
        src = ""
        for source in element.get("imageSources") or []:
            candidates = sorted(source.get("srcSet") or [], key=lambda s: abs(int(s.get("width") or 0) - 700))
            if candidates:
                src = candidates[0].get("src") or ""
                break
        if not src:
            images = [i for i in (element.get("media") or {}).get("allImages") or []
                      if not (i.get("fields") or {}).get("isMaster")]
            images.sort(key=lambda i: abs(int((i.get("fields") or {}).get("width") or 0) - 1000))
            src = images[0]["url"] if images else ""
        data = element.get("data") or {}
        caption = " ".join(x for x in (plain_text(data.get("caption")), plain_text(data.get("credit"))
                                       if element.get("displayCredit") else "") if x)
        return src, caption

    def live_update(self, block):
        when = format_time(parse_time(block.get("blockFirstPublished")), "%I:%M %p").lstrip("0")
        title = plain_text(block.get("title"))
        content = self.clean("".join(self.element_html(e) for e in block.get("elements", [])))
        if not content and not title:
            return ""
        head = f"<h3>{html.escape(title)}</h3>" if title else ""
        return f'<section class="update"><div class="when">{when}</div>{head}{content}</section>'

    def related(self, path, data):
        """The site's own "More on this story" package, or its "Related stories" list."""
        if data.get("hasStoryPackage"):
            url = f"{ONWARD}/story-package{path}.json?dcr=true"
        elif data.get("hasRelated"):
            url = f"{ONWARD}/related{path}.json?dcr=true"
        else:
            return []
        try:
            onward = self.fetcher.json(url)
        except Exception:
            return []  # the article is still worth showing without its extras
        stories = []
        for trail in onward.get("trails") or []:
            link = self.local_link(trail.get("url"))
            if not link or link == self.local_link(ORIGIN + path) or len(stories) >= RELATED_LIMIT:
                continue
            images = trail.get("carouselImages") or {}
            stories.append(story(trail.get("headline") or trail.get("linkText"), link,
                                 image=images.get("300") or trail.get("image") or "",
                                 published=parse_time(trail.get("webPublicationDate")),
                                 live=bool(trail.get("isLiveBlog"))))
        return [(onward.get("heading") or "Related stories", stories)] if stories else []
