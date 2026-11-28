"""The Verge. The front page comes from the Next.js data its homepage embeds; articles are read from their
server-rendered pages. Recommendations are the article's "Related" box plus its "More in <section>" list."""

import html
import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import (NotAnArticle, Site, clean_html, ld_json, link_stories, next_data, parse_time, plain_text,
                       safe_url, srcset_pick, story)
from lite.sites.feeds import feed_items

ORIGIN = "https://www.theverge.com"
# Articles live at /<category>/<numeric id>/<slug>.
ARTICLE_PATH = re.compile(r"/[a-z0-9-]+/\d{5,}/[a-z0-9-]+/?")
# Only full posts: quick posts are a line or two pointing elsewhere, streams are topic pages.
POST_TYPES = {"PostResourceType"}
SKIP_CATEGORIES = {"Deals", "Sponsored"}
BODY_DROP = [".duet--article--related", "[class*=newsletter]", "[class*=ad-slot]", "[class*=commerce]",
             "[class*=product-]"]
JUNK = re.compile(r"(?i)^(?:related$|follow topics and authors|see all|"
                  r"this is .{0,40}, an? (?:weekly|daily) newsletter)")
RELATED_LIMIT = 8
esc = html.escape
# Product cards: a deals roundup is almost all of these, and reviews have one or two. Their class names are
# build hashes (gc3ws2…), so only the card's own duet-- name and its structure are relied on.
PRODUCT_CARD = ".duet--article--product-card"
PRODUCT_GRID = ".duet--article--product-grid"  # the cards plus "What are you looking for?" filter buttons
BUY_LINK = re.compile(r"^\$?[\d,.]+\S*\s+at\s+\S", re.I)  # "$149 at Amazon"
PRICE = re.compile(r"^\$[\d,.]+$|^\d+% off$", re.I)
TRACKING_PARAMS = re.compile(r"^(?:utm_.*|tag|ref|ref_|linkcode|ascsubtag|irclickid|irgwc|clickid|subid\d?|"
                             r"aff_?.*|afsrc|sharedid|camref|pubref|u1)$", re.I)


def direct_link(href):
    """The shop's own page for an affiliate link: the address inside a redirect (goto.walmart.com/…?u=,
    bestbuy.7tiv.net/…?u=, skimlinks' ?url=), without tracking parameters (Amazon's ?tag=, utm_*)."""
    parts = urllib.parse.urlsplit(href)
    query = urllib.parse.parse_qsl(parts.query)
    for key, value in query:
        if key.lower() in ("u", "url", "murl", "dest") and value.startswith(("https://", "http://")):
            return direct_link(value)
    kept = [(k, v) for k, v in query if not TRACKING_PARAMS.match(k)]
    if re.search(r"(^|\.)amazon\.[a-z.]+$", parts.netloc, re.I):
        kept = []  # /dp/<id> is the whole address
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(kept), ""))


def read_card(card, origin, local_link):
    """A product card's parts: picture, name, prices, the Verge's words about it, and the shops selling it."""
    img = card.find("img")
    image = ""
    if img:
        image = srcset_pick(img.get("srcset"), 400) or img.get("src") or ""
        image = re.sub(r"([?&])w=\d+", r"\g<1>w=400", urllib.parse.urljoin(origin, image))
    name = card.find(["h3", "h2", "h4"])
    prices = []
    holder = name.find_next_sibling() if name else None
    for span in holder.find_all("span") if holder else []:
        text = re.sub(r"\s+", "", span.get_text()).replace("%off", "% off")
        if PRICE.match(text) and text not in prices:
            prices.append(text)
    paras = "".join(str(x) for x in card.find_all("p"))
    words = clean_html(paras, origin, local_link) if paras else ""
    words = re.sub(r"</p>\s*<p>", " ", words)
    words = re.sub(r"^<p>|</p>$", "", words.strip())
    shops = [(a.get_text(" ", strip=True), direct_link(urllib.parse.urljoin(origin, a["href"])))
             for a in card.find_all("a", href=True) if BUY_LINK.match(a.get_text(" ", strip=True))]
    return {"name": name.get_text(" ", strip=True) if name else "", "image": image,
            "price": next((x for x in prices if x.startswith("$")), ""),
            "was": next((x for x in prices[1:] if x.startswith("$")), ""),
            "off": next((x for x in prices if x.endswith("off")), ""), "words": words, "shops": shops}


def deals_html(cards, first_id):
    """A grid of deal cards like the Verge's own (two across on a phone): square picture, name, price with the
    old one struck through, four lines of the write-up with "Read more", and a button per shop."""
    out = []
    for i, c in enumerate(cards):
        if not c["name"]:
            continue
        img = (f'<img src="{esc(safe_url(c["image"]))}" alt="" loading="lazy">' if c["image"] else
               '<span class="dnoimg"></span>')
        price = "".join(x for x in (
            f'<b>{esc(c["price"])}</b>' if c["price"] else "",
            f' <s>{esc(c["was"])}</s>' if c["was"] else "",
            f' <span class="off">{esc(c["off"])}</span>' if c["off"] else ""))
        words = ""
        if c["words"]:
            plain = re.sub(r"<[^>]+>", "", c["words"])
            if len(plain) > 110:
                box = f"dm{first_id + i}"
                words = (f'<input type="checkbox" id="{box}" class="dt"><p class="dd">{c["words"]}</p>'
                         f'<label for="{box}" class="dm"></label>')
            else:
                words = f'<p class="dd">{c["words"]}</p>'
        shops = "".join(f'<a href="{esc(safe_url(url))}" target="_blank" rel="noopener noreferrer">{esc(label)}</a>'
                        for label, url in c["shops"])
        out.append(f'<div class="deal">{img}<h3>{esc(c["name"])}</h3>'
                   f'{f"<p class=dp>{price}</p>" if price else ""}{words}'
                   f'{f"<div class=shops>{shops}</div>" if shops else ""}</div>')
    one = " one" if len(out) == 1 else ""
    return f'<div class="deals{one}">{"".join(out)}</div>' if out else ""


def take_products(container, soup, origin, local_link):
    """Swap product grids and cards for placeholders (cleaning would drop them with the shopping widgets) and
    return each one's cards, for deals_html() to draw after cleaning."""
    groups = []

    def placeholder(cards):
        groups.append(cards)
        marker = soup.new_tag("p")
        marker.string = f"@@deals{len(groups) - 1}@@"
        return marker
    for grid in container.select(PRODUCT_GRID):  # the filter buttons ("What are you looking for?") stay out
        grid.replace_with(placeholder([read_card(c, origin, local_link) for c in grid.select(PRODUCT_CARD)]))
    for card in container.select(PRODUCT_CARD):
        card.replace_with(placeholder([read_card(card, origin, local_link)]))
    return groups


def put_products(body, groups):
    count = [0]

    def draw(m):
        cards = groups[int(m.group(1))]
        start = count[0]
        count[0] += len(cards)
        return deals_html(cards, start)
    return re.sub(r"<p>@@deals(\d+)@@</p>", draw, body)


def post_image(node, width=400):
    for holder in (node.get("promo") or {}, node.get("ledeMedia") or {}):
        url = (((holder.get("image") or {}).get("thumbnails") or {}).get("horizontal") or {}).get("url")
        if url:
            return f"{url}&w={width}"
    return ""


class Verge(Site):
    key = "verge"
    slug = "verge"
    name = "The Verge"
    brand = "Verge"
    tagline = "Tech, science and culture"
    accent = "#5200ff"
    origin = ORIGIN
    group = "Tech"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        host = urllib.parse.urlsplit(self.origin).netloc
        if parts.netloc in (host, host.removeprefix("www.")) and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def stories(self, nodes, seen):
        stories = []
        for node in nodes or []:
            if not isinstance(node, dict) or node.get("__typename") not in POST_TYPES:
                continue
            link = self.local_link(node.get("permalink"))
            category = plain_text((node.get("primaryCategory") or {}).get("title"))
            if not link or link in seen or category in SKIP_CATEGORIES:
                continue
            seen.add(link)
            st = story(node.get("title") or (node.get("promo") or {}).get("headline"), link, image=post_image(node),
                       summary=(node.get("dek") or {}).get("html"), published=parse_time(node.get("publishedAt")),
                       live=bool(node.get("liveBadge")), kicker=category)
            st["lead_image"] = post_image(node, 1000)
            stories.append(st)
        return stories

    def front(self):
        data = next_data(self.fetcher.get(ORIGIN + "/")[1])
        responses = (((data.get("props") or {}).get("pageProps") or {}).get("hydration") or {}).get("responses") or []
        home = ((responses[0].get("data") or {}).get("resource") or {}) if responses else {}
        seen = set()
        sections = [("Top stories", self.stories(((home.get("hero") or {}).get("posts") or {}).get("nodes"), seen)),
                    ("Latest", self.stories((home.get("posts") or {}).get("nodes"), seen))]
        for section in home.get("curatedContentSections") or []:
            sections.append((plain_text(section.get("title")),
                             self.stories((section.get("posts") or {}).get("nodes"), seen)))
        return {"sections": [(name, stories) for name, stories in sections if name and stories]}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article", "Review", "BlogPosting"})
        first = soup.select_one(".duet--article--article-body-component")
        if not ld or first is None:
            raise NotAnArticle(path)
        container = first.parent  # body paragraphs and photo blocks are siblings in one container
        products = take_products(container, soup, self.origin, self.local_link)
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        section = ld.get("articleSection")
        return {
            "title": plain_text(ld.get("headline")),
            "dek": plain_text(ld.get("description")),
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")),
            "published": parse_time(ld.get("datePublished")),
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": put_products(clean_html(container, self.origin, self.local_link, drop=BODY_DROP,
                                            junk_text=JUNK), products),
            "source": final_url,
            "kicker": plain_text(section[0] if isinstance(section, list) and section else section),
            "related": self.related(soup, path),
        }

    def related(self, soup, path):
        here = self.local_link(self.origin + path)
        lists = []
        box = soup.select_one(".duet--article--related")
        if box:
            lists.append(("Related", box))
        for heading in soup.select(".duet--layout--article-recirc h2, .duet--layout--article-recirc h3"):
            title = heading.get_text(" ", strip=True)
            if title.startswith("More in"):
                block = heading
                while block.parent and len({a["href"] for a in block.find_all("a", href=True)
                                            if self.local_link(a["href"])}) < 3:
                    block = block.parent
                lists.append((title, block))
                break
        related, seen = [], {here}
        for title, block in lists:
            stories = [st for st in link_stories(block, self.local_link, min_title=15) if st["link"] not in seen]
            seen.update(st["link"] for st in stories)
            if stories:
                related.append((title, stories[:RELATED_LIMIT]))
        return related


class FieldGulls(Verge):
    """Field Gulls, SB Nation's Seattle Seahawks site: Vox Media's platform, like The Verge, so articles are read
    the same way; the front page comes from its RSS feed."""
    key = "fieldgulls"
    slug = "fieldgulls"
    name = "Field Gulls"
    brand = "Field Gulls"
    tagline = "Seattle Seahawks news and analysis"
    accent = "#002244"
    origin = "https://www.fieldgulls.com"
    group = "Sports"

    def front(self):
        stories = []
        for item in feed_items(self.fetcher.get(self.origin + "/rss/index.xml", accept="application/atom+xml, */*")[1]):
            link = self.local_link(item["link"])
            if link:
                st = story(item["title"], link, image=item["image"], summary=item["summary"], published=item["published"])
                st["lead_image"] = item["image"]
                stories.append(st)
        return {"sections": [("Latest", stories)]} if stories else {"sections": []}
