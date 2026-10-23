"""The Verge. The front page comes from the Next.js data its homepage embeds; articles are read from their
server-rendered pages. Recommendations are the article's "Related" box plus its "More in <section>" list."""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, link_stories, next_data, parse_time, plain_text, story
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
            "body": clean_html(container, self.origin, self.local_link, drop=BODY_DROP, junk_text=JUNK),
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
