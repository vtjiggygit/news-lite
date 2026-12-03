"""Slashdot. Its pages answer a phone browser with a bot challenge but serve desktop browsers, so both the
front page and stories are fetched as a desktop browser. A story is its summary (usually quoting the source)
plus a link to the source; comments aren't shown."""

import re
import urllib.parse
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, link_stories, plain_text

ORIGIN = "https://slashdot.org"
DESKTOP = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/124.0 Safari/537.36"}
# Stories: //<section>.slashdot.org/story/<yy>/<mm>/<dd>/<id>/<slug>; any section host serves any story.
STORY_PATH = re.compile(r"/story/\d{2}/\d{2}/\d{2}/\d+/[A-Za-z0-9_-]+/?")
WHEN = re.compile(r"(\w+ \d{1,2}, \d{4}) @(\d{1,2}:\d{2}[AP]M)")


def eastern_offset(local):
    """Hours behind UTC for a US Eastern wall-clock time: 4 from the second Sunday of March to the first
    Sunday of November (2 AM), else 5. (The server has no time zone database.)"""
    def sunday(month, nth):
        first = datetime(local.year, month, 1)
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1), hours=2)
    return 4 if sunday(3, 2) <= local < sunday(11, 1) else 5


def when(item):
    """The story's time; Slashdot shows US Eastern time."""
    t = item.find("time")
    m = WHEN.search(t.get_text(" ", strip=True)) if t else None
    if not m:
        return None
    try:
        local = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%B %d, %Y %I:%M%p")
    except ValueError:
        return None
    return (local + timedelta(hours=eastern_offset(local))).replace(tzinfo=timezone.utc)


def dept(item):
    d = item.select_one(".dept-text")
    return f"from the {d.get_text(strip=True)} dept." if d else ""


class Slashdot(Site):
    key = "slashdot"
    slug = "slashdot"
    name = "Slashdot"
    brand = "Slashdot"
    tagline = "News for nerds, stuff that matters"
    accent = "#016765"
    origin = ORIGIN
    group = "Tech"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        host = parts.netloc.lower()
        if (host == "slashdot.org" or host.endswith(".slashdot.org")) and STORY_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(ORIGIN + "/", headers=DESKTOP)[1], "lxml")
        stories, items = [], {}
        for item in soup.select("article.fhitem-story"):
            found = link_stories(item.select_one(".story-title") or item, self.local_link, min_title=8, base=ORIGIN)
            if not found:
                continue
            st = found[0]
            items[st["link"].split("/read", 1)[1]] = str(item)
            st["image"] = ""  # the only pictures are small topic icons
            text = item.select_one(".body .p")
            st["summary"] = plain_text(text.get_text(" ", strip=True))[:300] if text else ""
            st["kicker"] = dept(item)
            st["published"] = when(item)
            stories.append(st)
        if items:
            self.__dict__["_items"] = items
        return {"sections": [("Stories", stories)]} if stories else {"sections": []}

    def article(self, path):
        # The front page holds each story's whole summary, so a story listed there needs no request of its own
        # (Slashdot answers bursts of story requests with 503s and timeouts).
        cached = self.__dict__.get("_items", {}).get(path)
        if cached:
            final_url, page = ORIGIN + path, cached
        else:
            final_url, page = self.fetcher.get(ORIGIN + path, headers=DESKTOP)
        soup = BeautifulSoup(page, "lxml")
        item = soup.select_one("article.fhitem-story")
        text = item.select_one(".body .p") if item else None
        if text is None:
            raise NotAnArticle(path)
        title = item.select_one(".story-title a")
        source = item.select_one("a.story-sourcelnk")
        # The summary is loose text with <br><br> between paragraphs.
        inner = "".join(str(c) for c in text.contents)
        paras = [p for p in re.split(r"(?:<br\s*/?>\s*){2,}", inner) if p.strip()]
        body = clean_html("".join(f"<p>{p}</p>" for p in paras), ORIGIN, self.local_link)
        if source is not None and source.get("href", "").startswith("http"):
            label = plain_text(source.get_text(strip=True)).strip("() ")
            body += f'<p><a href="{source["href"]}">Read the source: {label} ↗</a></p>'
        byline = item.select_one(".story-byline a")
        return {
            "title": plain_text(title.get_text(" ", strip=True)) if title else "",
            "dek": "",
            "byline": byline.get_text(strip=True) if byline else "",
            "published": when(item),
            "image": "",
            "caption": "",
            "body": body,
            "source": final_url,
            "kicker": dept(item),
            "related": [],
        }
