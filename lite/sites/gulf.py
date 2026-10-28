"""Gulf newspapers: Khaleej Times (Dubai) and Gulf Times (Doha).

Khaleej Times runs on Quintype: the front page comes from its section feeds (/api/v1/collections/<name>.rss), and
an article from its story API (/api/v1/stories-by-slug), whose story elements are rendered here: text, headings,
pictures and quotes, without embeds or "Also read" links.

Gulf Times: the front page comes from its section feeds (/rssFeed/<n>), and an article from its page
(div.article-body plus the page's schema.org data).
"""

import html
import re
import urllib.error
import urllib.parse
from datetime import datetime, timezone

from lite.core import NotAnArticle, NotAvailable, clean_html, plain_text
from lite.sites.newsrooms import FeedFront

KT_IMAGES = "https://imgengine.khaleejtimes.com/"
# Story elements kept in an article, by type (and text subtype); embeds, "also read" lists and calls to action
# are left out.
KT_JUNK = re.compile(r"(?i)^(?:stay up to date with the latest news|follow kt on|also read|for the latest news|"
                     r"click here to (?:join|follow|subscribe))")
KT_TEXT_SUBTYPES = {None, "", "quote", "blockquote", "blurb", "summary", "q-and-a", "question", "answer", "bigfact"}


class KhaleejTimes(FeedFront):
    key = "khaleejtimes"
    slug = "khaleejtimes"
    name = "Khaleej Times"
    brand = "Khaleej Times"
    tagline = "UAE and Gulf news from Dubai"
    accent = "#c4161c"
    origin = "https://www.khaleejtimes.com"
    group = "News"
    feeds = [("Top stories", "https://www.khaleejtimes.com/api/v1/collections/top-section.rss"),
             ("UAE", "https://www.khaleejtimes.com/api/v1/collections/uae.rss"),
             ("Business", "https://www.khaleejtimes.com/api/v1/collections/business.rss"),
             ("Sports", "https://www.khaleejtimes.com/api/v1/collections/sports.rss")]
    # Stories: /<section>[/<subsection>...]/<slug of three or more words>; not videos, galleries or site pages
    article_path = re.compile(r"/(?!videos/|api/|author/|topic/|tags?/)[a-z0-9-]+(?:/[a-z0-9-]+)*/[a-z0-9]+(?:-[a-z0-9]+){2,}")

    @staticmethod
    def picture(key, width=900):
        return f"{KT_IMAGES}{urllib.parse.quote(key)}?width={width}" if key else ""

    def front(self):
        front = super().front()
        for _, stories in front["sections"]:
            for st in stories:  # the feeds' pictures come in full size
                if st["image"].startswith(KT_IMAGES):
                    base = st["image"].split("?")[0]
                    st["image"], st["lead_image"] = base + "?width=400", base + "?width=900"
        return front

    def element_html(self, el):
        kind, sub = el.get("type"), el.get("subtype")
        esc = html.escape
        if kind == "text" and sub in KT_TEXT_SUBTYPES:
            text = el.get("text") or ""
            return f"<blockquote>{text}</blockquote>" if sub in ("quote", "blockquote") else text
        if kind == "title":
            return f"<h2>{esc(plain_text(el.get('text')))}</h2>"
        if kind == "image" and el.get("image-s3-key"):
            caption = plain_text(el.get("title"))
            cap = f"<figcaption>{esc(caption)}</figcaption>" if caption else ""
            return f'<figure><img src="{esc(self.picture(el["image-s3-key"]))}" alt="">{cap}</figure>'
        if kind == "composite" and sub == "image-gallery":
            return "".join(self.element_html(e) for e in el.get("story-elements") or [])
        return ""

    def article(self, path):
        api = f"{self.origin}/api/v1/stories-by-slug?slug={urllib.parse.quote(path.lstrip('/'))}"
        try:
            story = (self.fetcher.json(api) or {}).get("story") or {}
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise NotAnArticle(path) from exc
            raise
        if not story or story.get("story-template") in ("video", "photo"):
            raise NotAnArticle(path)
        if str(story.get("access") or "").lower() == "subscription":
            raise NotAvailable("This Khaleej Times story is for subscribers, so it opens on khaleejtimes.com.")
        elements = [e for card in story.get("cards") or [] for e in card.get("story-elements") or []]
        body = clean_html("".join(self.element_html(e) for e in elements), self.origin, self.local_link, junk_text=KT_JUNK)
        if len(plain_text(body)) < 150:
            raise NotAnArticle(path)
        published = story.get("published-at") or story.get("first-published-at")
        section = (story.get("sections") or [{}])[0]
        return {
            "title": plain_text(story.get("headline")),
            "dek": plain_text(story.get("subheadline")),
            "byline": plain_text(story.get("author-name")),
            "published": datetime.fromtimestamp(published / 1000, timezone.utc) if published else None,
            "image": self.picture(story.get("hero-image-s3-key")),
            "caption": plain_text(story.get("hero-image-caption")),
            "body": body,
            "source": story.get("url") or self.origin + path,
            "kicker": plain_text(section.get("display-name") or section.get("name")),
            "related": [],
        }


class GulfTimes(FeedFront):
    key = "gulftimes"
    slug = "gulftimes"
    name = "Gulf Times"
    brand = "Gulf Times"
    tagline = "Qatar and Gulf news from Doha"
    accent = "#8a1538"
    origin = "https://www.gulf-times.com"
    group = "News"
    feeds = [("Qatar", "https://www.gulf-times.com/rssFeed/8"), ("Region", "https://www.gulf-times.com/rssFeed/6"),
             ("International", "https://www.gulf-times.com/rssFeed/9"), ("Business", "https://www.gulf-times.com/rssFeed/2"),
             ("Sport", "https://www.gulf-times.com/rssFeed/3")]
    # Stories: /article/<id>/<section>[/<subsection>]/<slug>; not the media section's video round-ups
    article_path = re.compile(r"/article/\d+/(?!media/)[a-z0-9-]+(?:/[a-z0-9-]+)*/[a-z0-9-]+")
    body_selector = "div.article-body"
    body_drop = ["[class*=related]", "[class*=newsletter]", "[class*=share]", "[class*=adv]", "[class*=tags]"]
    junk_text = re.compile(r"(?i)^(?:also read|related:|follow (?:us|gulf times))")

    def front(self):
        front = super().front()  # its feeds carry 50 stories each
        return dict(front, sections=[(name, stories[:20]) for name, stories in front["sections"]])
