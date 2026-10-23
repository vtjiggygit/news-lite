"""The Points Guy, read from the Next.js data (__NEXT_DATA__) its pages embed.

Article bodies are Mobiledoc documents; they're rendered here with only the editorial pieces
(text, lists, figures, headings, tables). Credit-card offer widgets, sponsored tiles and promo
blocks are left out.
"""

import html
import re
import time
import urllib.parse

from lite.core import NotAnArticle, Site, clean_html, next_data, parse_time, plain_text, story

ORIGIN = "https://thepointsguy.com"
# Front-page lists worth reading, in page order. The rest of the page is card offers and promos.
FRONT_SECTIONS = [("Top stories", ("breaking", "articles")), ("Latest", ("news", "latest")),
                  ("Aviation", ("news", "aviation")), ("Credit cards", ("news", "cards")),
                  ("Hotels", ("news", "hotels")), ("Loyalty", ("news", "loyalty")), ("Cruises", ("news", "cruises"))]
ARTICLE_PATH = re.compile(r"(?:/[a-z0-9-]+){1,3}/?")
# Credit-card review pages are affiliate product pages (and a different page type), not articles.
NOT_ARTICLE_PREFIXES = ("/credit-cards/reviews/",)
NOT_ARTICLE = {"oc", "apply", "author", "tag", "category", "topic", "search", "newsletters", "about", "privacy-policy",
               "terms-of-use", "contact", "careers", "points-valuations", "card-offers"}
MARKUP_TAGS = {"a", "b", "strong", "em", "i", "u", "sub", "sup", "code", "s"}
SECTION_TAGS = {"p", "h2", "h3", "h4", "blockquote"}
# Disclaimers and plugs TPG adds around card mentions.
JUNK = re.compile(r"(?i)^(?:for rates and fees (?:on|of) |the information for .{0,120} has been collected independently|editorial disclaimer|"
                  r"opinions expressed here|this post contains references to products|editor'?s note: this is a "
                  r"recurring post|related:|daily newsletter|sign up for|for rates and fees of|"
                  r"enrollment (?:is )?required)")
RELATED_LIMIT = 8


def resized(src, width):
    """TPG's image CDN resizes on request; the originals are ~2400px."""
    return f"{src.split('?')[0]}?width={width}" if src else ""


def is_sponsored(tile):
    return bool(tile.get("showPartnerBadge") or tile.get("partnerBadgeText") or tile.get("sponsorship")
                or tile.get("campaignId") not in (None, "", "None"))


class PointsGuy(Site):
    key = "tpg"
    slug = "tpg"
    tagline = "Points, miles and travel deals"
    name = "The Points Guy"
    brand = "TPG"
    accent = "#1a56c4"
    origin = ORIGIN
    group = "Points & travel"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        segments = [s for s in parts.path.split("/") if s]
        # Articles have multi-word slugs. One-word slugs are topic hubs (/cruise/norwegian/), and short
        # /credit-cards/ slugs are card product or category pages (/credit-cards/capital-one-venture/).
        # Articles have multi-word slugs; one-word slugs are topic hubs (/cruise/norwegian/). Card reviews
        # ("/credit-cards/…-card-review/") are affiliate product pages, and two-word /cruise/ slugs are
        # cruise-line hubs (/cruise/paul-gauguin/). Other product pages look like articles and get the
        # reader's "topic or product page" notice instead.
        slug = segments[-1] if segments else ""
        if ("-" not in slug or (segments[0] == "credit-cards" and slug.endswith("-review"))
                or (segments[0] == "cruise" and slug.count("-") < 2)):
            return None
        if (parts.netloc in ("thepointsguy.com", "www.thepointsguy.com") and ARTICLE_PATH.fullmatch(parts.path)
                and len(segments) >= 2 and segments[0] not in NOT_ARTICLE and len(segments[-1]) >= 6
                and not parts.path.startswith(NOT_ARTICLE_PREFIXES)):
            return parts.path
        return None

    def tile_story(self, tile, kicker_from_category=True):
        if not isinstance(tile, dict) or is_sponsored(tile):
            return None
        link = self.local_link(tile.get("pathname") or tile.get("url"))
        if not link or not tile.get("title"):
            return None
        src = (tile.get("featuredImage") or {}).get("src") or ""
        st = story(tile["title"], link, image=resized(src, 240), published=parse_time(tile.get("published")),
                   kicker=(tile.get("category") or {}).get("name", "") if kicker_from_category else "")
        st["lead_image"] = resized(src, 720)
        return st

    # -- front page
    def front(self):
        page = self.page_data("/")
        sections_data = page.get("sections")
        if not sections_data:
            raise RuntimeError("TPG sent its homepage without its page data")
        sections, seen = [], set()
        for name, (group, key) in FRONT_SECTIONS:
            stories = []
            for tile in (sections_data.get(group) or {}).get(key) or []:
                st = self.tile_story(tile)
                if st and st["link"] not in seen:
                    seen.add(st["link"])
                    stories.append(st)
            if stories:
                sections.append((name, stories))
        return {"sections": sections}

    def page_data(self, path, tries=3):
        """The page's Next.js pageProps. TPG now and then sends pages without them (sometimes twice in a row),
        so it's asked up to `tries` times, a moment apart."""
        for attempt in range(tries):
            props = (next_data(self.fetcher.get(ORIGIN + path)[1]).get("props") or {}).get("pageProps") or {}
            if props.get("sections") or props.get("propsType"):
                return props
            if attempt < tries - 1:
                time.sleep(0.7)
        return {}

    # -- article page
    def article(self, path):
        final_url = ORIGIN + path
        props = self.page_data(path)
        if not props:
            raise RuntimeError(f"TPG sent {path} without its page data")  # shown as "try again", not cached
        if props.get("propsType") != "Article":
            raise NotAnArticle(props.get("propsType"))
        queries = (props.get("dehydratedState") or {}).get("queries") or []
        def query_data(prefix):
            return next((((q.get("state") or {}).get("data") or {}) for q in queries
                         if q.get("queryHash", "").startswith(prefix)), {})
        art = query_data('["Article"').get("article")
        if not art:
            raise NotAnArticle(path)
        tiles = (query_data('["FilteredArticleTiles"').get("filteredArticleTiles") or {}).get("baseArticles")
        authors = ((art.get("authors") or {}).get("primaryAuthors") or [])
        image = art.get("featuredImage") or {}
        return {
            "title": plain_text(art.get("title")),
            "dek": plain_text(art.get("description")),
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if a.get("name")),
            "published": parse_time(art.get("published")),
            "image": resized(image.get("src"), 900),
            "caption": plain_text(image.get("credit")),
            "body": clean_html(self.mobiledoc(art.get("content") or {}), ORIGIN, self.local_link, junk_text=JUNK),
            "source": final_url,
            "kicker": plain_text((art.get("category") or {}).get("name")),
            "related": self.related(path, art.get("relatedStories") or [], tiles or []),
        }

    def related(self, path, related_stories, tiles):
        """TPG's related stories for this article; when it has none, the tiles it recommends instead."""
        for heading, items in (("Related stories", related_stories), ("More from The Points Guy", tiles)):
            stories = []
            for item in items:
                st = self.tile_story(item, kicker_from_category=False)
                if st and st["link"] != self.local_link(ORIGIN + path) and len(stories) < RELATED_LIMIT:
                    stories.append(st)
            if stories:
                return [(heading, stories)]
        return []

    # -- Mobiledoc (https://github.com/bustle/mobiledoc-kit/blob/master/MOBILEDOC.md) to HTML
    def mobiledoc(self, doc):
        markups, atoms, cards = doc.get("markups") or [], doc.get("atoms") or [], doc.get("cards") or []

        def markers_html(markers):
            out, open_tags = [], []
            for marker in markers:
                kind, opens, closes, value = marker[:4]
                for index in opens:
                    tag = markups[index][0].lower() if index < len(markups) else "span"
                    attrs = markups[index][1] if index < len(markups) and len(markups[index]) > 1 else []
                    pairs = dict(zip(attrs[::2], attrs[1::2]))
                    tag = tag if tag in MARKUP_TAGS else "span"
                    out.append(f'<a href="{html.escape(pairs.get("href", ""))}">' if tag == "a" else f"<{tag}>")
                    open_tags.append(tag)
                if kind == 0:
                    out.append(html.escape(str(value)))
                elif isinstance(value, int) and value < len(atoms) and len(atoms[value]) > 1:
                    out.append(html.escape(str(atoms[value][1])))  # atom: [name, text, payload]
                for _ in range(min(closes, len(open_tags))):
                    out.append(f"</{open_tags.pop()}>")
            out.extend(f"</{t}>" for t in reversed(open_tags))
            return "".join(out)

        parts = []
        for section in doc.get("sections") or []:
            kind = section[0]
            if kind == 1:
                tag = section[1].lower() if section[1].lower() in SECTION_TAGS else "p"
                parts.append(f"<{tag}>{markers_html(section[2])}</{tag}>")
            elif kind == 2:
                parts.append(f'<figure><img src="{html.escape(resized(section[1], 900))}" alt=""></figure>')
            elif kind == 3:
                tag = "ol" if section[1].lower() == "ol" else "ul"
                parts.append(f"<{tag}>" + "".join(f"<li>{markers_html(item)}</li>" for item in section[2]) + f"</{tag}>")
            elif kind == 10 and section[1] < len(cards):
                parts.append(self.card_html(*cards[section[1]][:2]))
        return "".join(parts)

    def card_html(self, name, payload):
        data = (payload or {}).get(name, payload) or {}
        esc = html.escape
        if name in ("tpgFigure", "image", "tpgImage"):
            image = data.get("image") or data
            src = image.get("src") or ""
            if not src:
                return ""
            caption = plain_text(data.get("caption") or image.get("caption"))
            cap = f"<figcaption>{esc(caption)}</figcaption>" if caption else ""
            return f'<figure><img src="{esc(resized(src, 900))}" alt="{esc(plain_text(image.get("alt")))}">{cap}</figure>'
        if name in ("tpgH2", "tpgH3"):
            tag = "h2" if name == "tpgH2" else "h3"
            return f"<{tag}>{esc(plain_text(data.get('title')))}</{tag}>"
        if name == "tpgTable":
            rows = data.get("rows") or []
            body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
            return f"<table><tbody>{body}</tbody></table>" if body else ""
        if name == "html":
            return data.get("html") or ""
        return ""  # card-offer widgets, newsletter call-outs, CTAs and the like
