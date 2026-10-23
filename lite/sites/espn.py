"""ESPN, read from its public JSON APIs: the front page is each league's news feed, and a story's text comes
from its content API (the same HTML its apps show). Live blogs and videos aren't stories here."""

import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from lite.core import NotAnArticle, Site, clean_html, parse_time, plain_text, story

LEAGUES = [("NFL", "football/nfl"), ("NBA", "basketball/nba"), ("MLB", "baseball/mlb"),
           ("College football", "football/college-football"), ("Soccer", "soccer/usa.1"), ("NHL", "hockey/nhl")]
# Stories: /<sport>/story/_/id/<id>[/<slug>]
STORY_PATH = re.compile(r"/[a-z0-9-]+/story/_/id/(\d+)(?:/[a-z0-9-]+)?/?")
PLACEHOLDER = re.compile(r"</?(?:photo|video|inline|alsosee|pullquote|embed|ad)\d*[^>]*>", re.I)


def picture(images):
    for img in images or []:
        if img.get("url", "").startswith("https://") and img.get("type") in ("header", "Media", None, "image"):
            return img["url"]
    return next((img["url"] for img in images or [] if img.get("url", "").startswith("https://")), "")


class Espn(Site):
    key = "espn"
    slug = "espn"
    name = "ESPN"
    brand = "ESPN"
    tagline = "NFL, NBA, MLB and more"
    accent = "#cc0000"
    origin = "https://www.espn.com"
    group = "Sports"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in ("www.espn.com", "espn.com") and STORY_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def league(self, path):
        data = self.fetcher.json(f"https://site.api.espn.com/apis/site/v2/sports/{path}/news?limit=15")
        stories = []
        for item in data.get("articles") or []:
            if item.get("type") not in ("Story", "HeadlineNews") or item.get("isLiveBlog"):
                continue
            link = self.local_link(((item.get("links") or {}).get("web") or {}).get("href"))
            if not link:
                continue
            st = story(item.get("headline"), link, image=picture(item.get("images")),
                       summary=item.get("description"), published=parse_time(item.get("published")))
            st["lead_image"] = st["image"]
            stories.append(st)
        return stories

    def front(self):
        with ThreadPoolExecutor(len(LEAGUES)) as pool:
            results = list(pool.map(lambda league: self.league(league[1]), LEAGUES))
        sections, seen = [], set()
        for (name, _), stories in zip(LEAGUES, results):
            fresh = [st for st in stories if st["link"] not in seen]
            seen.update(st["link"] for st in fresh)
            if fresh:
                sections.append((name, fresh))
        return {"sections": sections}

    def article(self, path):
        story_id = STORY_PATH.fullmatch(path).group(1)
        data = self.fetcher.json(f"https://content.core.api.espn.com/v1/sports/news/{story_id}")
        items = data.get("headlines") or []
        if not items or not items[0].get("story"):
            raise NotAnArticle(path)
        item = items[0]
        categories = [c.get("description") for c in item.get("categories") or [] if c.get("type") == "league"]
        return {
            "title": plain_text(item.get("headline")),
            "dek": plain_text(item.get("description")),
            "byline": plain_text(item.get("byline")),
            "published": parse_time(item.get("published")),
            "image": picture(item.get("images")),
            "caption": "",
            "body": clean_html(PLACEHOLDER.sub("", item["story"]), self.origin, self.local_link),
            "source": ((item.get("links") or {}).get("web") or {}).get("href") or self.origin + path,
            "kicker": plain_text(categories[0]) if categories else "",
            "related": [],
        }
