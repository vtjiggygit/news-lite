"""One Mile at a Time, read through its WordPress REST API (/wp-json/wp/v2/posts).

OMAAT doesn't list recommended posts under its articles, so there is no related section here.
"""

import re
import urllib.parse

from lite.core import NotAnArticle, Site, clean_html, parse_time, plain_text, story

ORIGIN = "https://onemileatatime.com"
API = ORIGIN + "/wp-json/wp/v2/posts"
# Posts live at /<category>/<slug>/ or /<slug>/; these are the categories...
CATEGORIES = {"news", "reviews", "guides", "insights", "deals", "community-stories"}
# ...and these top-level pages aren't posts (credit-card landing pages, archives, site pages).
NOT_POSTS = {"best-credit-cards", "category", "tag", "author", "page", "about-one-mile-at-a-time", "community",
             "wp-content", "wp-json", "feed", "contact", "advertiser-disclosure", "privacy-policy", "search"}
# Credit-card offer boxes, "apply now" buttons, newsletter and disclosure blocks inside posts.
BODY_DROP = ["[class*=single-card]", "[class*=btn-apply]", "[class*=term-and-conditions]",
             "[class*=card-offer]", "[class*=cc-]", "[class*=credit-card]", "[class*=offer-box]",
             "[class*=product]", ".wp-block-buttons", "[class*=cta]", "[class*=email]", "[class*=optin]"]
# Card-fee placeholders the live site fills in with JavaScript: ":AnnualFeeHiltonAspire:"
PLACEHOLDER = re.compile(r":[A-Z][A-Za-z0-9]{3,}:")
JUNK = re.compile(r"(?i)^(?:advertiser disclosure|the offers? (?:mentioned )?(?:below|above|in this post)|"
                  r"learn more about the|apply here|conversation guidelines|leave a comment)")


def section_name(path):
    first = [s for s in path.split("/") if s][0]
    return first.replace("-", " ").capitalize() if first in CATEGORIES else ""


def featured(post, size="medium_large"):
    media = ((post.get("_embedded") or {}).get("wp:featuredmedia") or [{}])[0] or {}
    sizes = (media.get("media_details") or {}).get("sizes") or {}
    return ((sizes.get(size) or sizes.get("large") or sizes.get("medium") or {}).get("source_url")
            or media.get("source_url") or "")


class Omat(Site):
    key = "omat"
    slug = "omaat"
    tagline = "Airline, hotel and points news from Ben Schlappig"
    name = "One Mile at a Time"
    brand = "OMAAT"
    accent = "#0b6fb8"
    origin = ORIGIN
    group = "Points & travel"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        segments = [s for s in parts.path.split("/") if s]
        if parts.netloc not in ("onemileatatime.com", "www.onemileatatime.com") or not re.fullmatch(
                r"[a-z0-9/-]+", parts.path):
            return None
        is_post = ((len(segments) == 2 and segments[0] in CATEGORIES)
                   or (len(segments) == 1 and segments[0] not in CATEGORIES | NOT_POSTS))
        return parts.path if is_post and len(segments[-1]) >= 4 else None

    def front(self):
        posts = self.fetcher.json(f"{API}?per_page=30&_embed=wp:featuredmedia")
        stories = []
        for post in posts:
            link = self.local_link(post.get("link"))
            if not link:
                continue
            st = story((post.get("title") or {}).get("rendered"), link, image=featured(post, "medium"),
                       summary=(post.get("excerpt") or {}).get("rendered"),
                       published=parse_time((post.get("date_gmt") or "") + "Z"),
                       kicker=section_name(link.split("/read", 1)[1]))
            st["lead_image"] = featured(post)
            stories.append(st)
        return {"sections": [("Latest", stories)]}

    def search(self, query, page=1):
        """OMAAT's own search (WordPress ranks by relevance), 20 posts a page."""
        posts = self.fetcher.json(f"{API}?search={urllib.parse.quote(query)}&per_page=20&page={page}"
                                  "&_embed=wp:featuredmedia") or []
        stories = []
        for post in posts:
            link = self.local_link(post.get("link"))
            if link:
                stories.append(story((post.get("title") or {}).get("rendered"), link, image=featured(post, "medium"),
                                     summary=(post.get("excerpt") or {}).get("rendered"),
                                     published=parse_time((post.get("date_gmt") or "") + "Z"),
                                     kicker=section_name(link.split("/read", 1)[1])))
        return {"stories": stories, "more": len(posts) == 20}

    def article(self, path):
        slug = [s for s in path.split("/") if s][-1]
        posts = self.fetcher.json(f"{API}?slug={urllib.parse.quote(slug)}&_embed=wp:featuredmedia")
        if not posts:
            raise NotAnArticle(path)
        post = posts[0]
        yoast = post.get("yoast_head_json") or {}
        return {
            "title": plain_text((post.get("title") or {}).get("rendered")),
            "dek": "",
            "byline": plain_text(yoast.get("author")),
            "published": parse_time((post.get("date_gmt") or "") + "Z"),
            "image": featured(post, "large"),
            "caption": "",
            "body": clean_html((post.get("content") or {}).get("rendered") or "", ORIGIN, self.local_link,
                               drop=BODY_DROP, junk_text=JUNK, strip_text=PLACEHOLDER),
            "source": post.get("link") or ORIGIN + path,
            "kicker": section_name(path),
            "related": [],
        }
