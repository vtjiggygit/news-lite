"""WordPress blogs read through their REST API (/wp-json/wp/v2/posts): the front page is the latest posts
and an article is looked up by its slug. Recommendations come from Jetpack's related posts when the API
includes them, else from a block on the article's own page (`related_selector`), else there are none."""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, parse_time, plain_text, srcset_pick, story

# First path segments that are never posts: archives, feeds, site plumbing.
NOT_POSTS = {"category", "tag", "tags", "author", "page", "wp-content", "wp-json", "wp-admin", "feed", "search",
             "about", "contact", "privacy-policy", "terms", "advertise", "topics", "topic", "newsletter"}
# A post's last path segment is a slug of three or more words.
POST_PATH = re.compile(r"/(?:[a-z0-9-]+/){0,6}[a-z0-9]+(?:-[a-z0-9]+){2,}/?")
RELATED_LIMIT = 8


def rendered(value):
    """A post field's HTML: WordPress gives {"rendered": ...}; some sites' APIs give the string itself."""
    return value.get("rendered") if isinstance(value, dict) else (value or "")


def featured(post, size="medium_large"):
    media = ((post.get("_embedded") or {}).get("wp:featuredmedia") or [{}])[0] or {}
    sizes = (media.get("media_details") or {}).get("sizes") or {}
    return ((sizes.get(size) or sizes.get("large") or sizes.get("medium") or {}).get("source_url")
            or media.get("source_url") or post.get("jetpack_featured_media_url") or "")


def first_category(post):
    for group in (post.get("_embedded") or {}).get("wp:term") or []:
        for term in group or []:
            if isinstance(term, dict) and term.get("taxonomy") == "category" and term.get("slug") != "uncategorized":
                return plain_text(term.get("name"))
    return ""


def post_time(post):
    return parse_time((post.get("date_gmt") or "") + "Z") if post.get("date_gmt") else None


def page_author(soup):
    ld = ld_json(soup, {"NewsArticle", "Article", "BlogPosting"})
    authors = ld.get("author") or []
    authors = [authors] if isinstance(authors, dict) else authors
    names = [plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")]
    meta = soup.find("meta", attrs={"name": "author"})
    return ", ".join(names) or plain_text(meta.get("content") if meta else "")


class WordPress(Site):
    body_drop = ()           # extra CSS selectors to delete from post bodies
    junk_text = None         # regex for boilerplate paragraphs
    strip_text = None        # regex for fragments to cut out of running text
    not_posts = frozenset()  # extra first path segments that aren't posts
    front_skip = None        # regex for post paths kept off the front page (deals, newsletters)
    related_selector = None  # CSS selector of the recommendations block on article pages
    related_heading = "Related"
    front_count = 30
    front_embed = "author,wp:featuredmedia,wp:term"  # what the front page's API request pulls in with each post

    @property
    def api(self):
        return self.origin + "/wp-json/wp/v2/posts"

    @property
    def hosts(self):
        host = urllib.parse.urlsplit(self.origin).netloc
        return {host, host.removeprefix("www."), "www." + host.removeprefix("www.")}

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc not in self.hosts or not POST_PATH.fullmatch(parts.path):
            return None
        first = [s for s in parts.path.split("/") if s][0]
        return None if first in NOT_POSTS or first in self.not_posts else parts.path

    def prepare_content(self, content):
        """A hook for outlets whose post HTML needs adjusting before it's cleaned."""
        return content

    def post_slug(self, path):
        """The post's WordPress slug: the last part of its path."""
        return [s for s in path.split("/") if s][-1]

    def post_byline(self, post):
        authors = (post.get("_embedded") or {}).get("author") or []
        return (plain_text((post.get("yoast_head_json") or {}).get("author"))
                or ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")))

    def post_story(self, post, image_size="medium"):
        link = self.local_link(post.get("link"))
        if not link:
            return None
        st = story(rendered(post.get("title")), link, image=featured(post, image_size),
                   summary=rendered(post.get("excerpt")), published=post_time(post),
                   kicker=first_category(post))
        st["lead_image"] = featured(post)
        return st

    @property
    def recent(self):
        """Slug -> post (content included) from the last front-page request, so opening a story from the front
        doesn't need the API's slug lookup, which some sites answer slowly (GeekWire's takes 10-15 s)."""
        return self.__dict__.setdefault("_recent", {})

    def front(self):
        posts = self.fetcher.json(f"{self.api}?per_page={self.front_count}&_embed={self.front_embed}")
        recent = {p["slug"]: p for p in posts or [] if isinstance(p, dict) and p.get("slug") and p.get("content")}
        if recent:
            self.__dict__["_recent"] = recent
        stories = [st for st in map(self.post_story, posts)
                   if st and not (self.front_skip and self.front_skip.search(st["link"]))]
        return {"sections": [("Latest", stories)]}

    def search(self, query, page=1):
        """The blog's own search (WordPress ranks by relevance), 20 posts a page."""
        # Only the pictures come along: authors and categories make some sites' APIs too slow for search.
        posts = self.fetcher.json(f"{self.api}?search={urllib.parse.quote(query)}&per_page=20&page={page}"
                                  f"&_embed=wp:featuredmedia")
        stories = [st for st in map(self.post_story, posts or []) if st]
        return {"stories": stories, "more": len(posts or []) == 20}

    def article(self, path):
        slug = self.post_slug(path)
        hit = self.recent.get(slug)
        # (Only when the front request pulled in authors and categories too, so nothing is missing.)
        posts = [hit] if hit and self.front_embed == "author,wp:featuredmedia,wp:term" else self.fetcher.json(
            f"{self.api}?slug={urllib.parse.quote(slug)}&_embed=author,wp:featuredmedia,wp:term")
        if not posts:
            raise NotAnArticle(path)
        post = posts[0]
        byline = self.post_byline(post)
        source = post.get("link") or self.origin + path
        page = None  # the article's own page, fetched only when the API lacks something
        if not byline or (self.related_selector and not post.get("jetpack-related-posts")):
            try:
                page = BeautifulSoup(self.fetcher.get(source)[1], "lxml")
            except Exception:
                pass  # the article is still worth showing without them
        if not byline and page:
            byline = page_author(page)
        return {
            "title": plain_text(rendered(post.get("title"))),
            "dek": "",
            "byline": byline,
            "published": post_time(post),
            "image": featured(post, "large"),
            "caption": "",
            "body": clean_html(self.prepare_content(rendered(post.get("content"))), self.origin, self.local_link,
                               drop=self.body_drop, junk_text=self.junk_text, strip_text=self.strip_text),
            "source": source,
            "kicker": first_category(post),
            "related": self.related(post, source, page),
        }

    def related(self, post, source, page):
        here = self.local_link(source)
        stories = []
        for item in post.get("jetpack-related-posts") or []:
            link = self.local_link(item.get("url"))
            if link and link != here:
                image = item.get("img") or {}
                stories.append(story(item.get("title"), link, image=image.get("src") or "",
                                     published=parse_time(item.get("date")), kicker=item.get("context") or ""))
        if not stories and self.related_selector and page:
            stories = self.links_in(page.select(self.related_selector), here)
        seen, unique = set(), []
        for st in stories:
            if st["link"] not in seen:
                seen.add(st["link"])
                unique.append(st)
        return [(self.related_heading, unique[:RELATED_LIMIT])] if unique else []

    def links_in(self, blocks, here):
        """Stories from the post links inside recommendation blocks; the title is the longest link text
        pointing at each post and the image the first picture near it."""
        found = {}
        for block in blocks:
            for a in block.find_all("a", href=True):
                link = self.local_link(a["href"])
                if not link or link == here:
                    continue
                entry = found.setdefault(link, {"title": "", "image": ""})
                text = a.get_text(" ", strip=True)
                if len(text) > len(entry["title"]):
                    entry["title"] = text
                img = a.find("img") or (a.parent.find("img") if a.parent else None)
                if img and not entry["image"]:
                    entry["image"] = (img.get("data-src") or img.get("data-lazy-src")
                                      or srcset_pick(img.get("data-srcset") or img.get("srcset"), 300)
                                      or img.get("src") or "")
                if not entry["image"] and a.get("style") and "url(" in a["style"]:
                    entry["image"] = re.search(r"url\(['\"]?([^'\")]+)", a["style"]).group(1)
        return [story(e["title"], link, image=e["image"] if e["image"].startswith("https://") else "")
                for link, e in found.items() if len(e["title"]) >= 15]
