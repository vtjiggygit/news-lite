"""Fresher news (2026-12-03; a breaking-news bar was tried and removed the same day as distracting):

- newest(): every story on every listed outlet's front page, newest first (published time, else first-seen);
  drawn as the "Latest" card on the home page and the full /latest page.
- FastLane: the RSS feeds of the fast-moving outlets are read every minute; stories newer than their front
  page's last read join that front as "Just in" until the front page catches up.
- NEW_PILL_JS: the home page asks /newcount every minute while it's on screen and shows "↑ N new stories".
"""

import html
import re
import threading
import time

from lite import fresh as fresh_mod
from lite.core import feed_item, fresh_bar, page_html, story
from lite.sites.feeds import feed_items

esc = html.escape

FAST_FEEDS = {
    "bbc": "https://feeds.bbci.co.uk/news/rss.xml",
    "guardian": "https://www.theguardian.com/us/rss",
    "npr": "https://feeds.npr.org/1001/rss.xml",
    "ndtv": "https://feeds.feedburner.com/ndtvnews-top-stories",
    "toi": "https://timesofindia.indiatimes.com/rssfeedstopstories.cms",
    "seattletimes": "https://www.seattletimes.com/feed/",
    "aljazeera": "https://www.aljazeera.com/xml/rss/all.xml",
    "komo": "https://komonews.com/news/local.rss",
    "cbsnews": "https://www.cbsnews.com/latest/rss/main",
    "nbcnews": "https://feeds.nbcnews.com/nbcnews/public/news",
}
FAST_EVERY = 60          # seconds between reads of the fast feeds
FAST_KEEP = 3 * 3600     # feed stories older than this aren't added to a front page
LATEST_CARD = 15
LATEST_PAGE = 150


def when_ts(st):
    when, _ = fresh_mod.story_time(st)
    return when.timestamp() if when else None


def newest(fronts, listed, cutoff=None, limit=None, now=None):
    """[(site, story)] from the `listed` outlets' fronts, newest first. Undated stories without a first-seen
    estimate, and anything dated in the future, are left out."""
    now = now or time.time()
    listed = set(listed)
    seen, found = set(), []
    for site, front in fronts or []:
        if site not in listed:
            continue
        for _, stories in front.get("sections") or []:
            for st in stories:
                ts = when_ts(st)
                if ts is None or ts > now + 300 or st["link"] in seen:
                    continue
                if cutoff and ts < cutoff:
                    continue
                seen.add(st["link"])
                found.append((ts, site, st))
    found.sort(key=lambda x: -x[0])
    return [(site, st) for _, site, st in found[:limit]]


def count_newer(fronts, listed, since):
    return sum(1 for _, st in newest(fronts, listed) if (when_ts(st) or 0) > since)


# --------------------------------------------------------------------------- the fast lane

def _title_key(title):
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


class FastLane:
    """Reads FAST_FEEDS every minute; merge() adds their newest stories to an outlet's front page."""

    def __init__(self, sites, fetcher, log):
        self.sites = {s.slug: s for s in sites if s.slug in FAST_FEEDS}
        self.fetcher, self.log = fetcher, log
        self.items = {}  # slug -> [story]
        self.lock = threading.Lock()

    def poll(self):
        """Read every fast feed once; True when any has a story it didn't have before."""
        changed = False
        for slug, site in self.sites.items():
            try:
                xml = self.fetcher.get(FAST_FEEDS[slug], accept="application/rss+xml, application/xml, */*")[1]
                entries = feed_items(xml)
            except Exception as exc:
                self.log("fast lane: %s failed: %r", slug, exc)
                continue
            stories = []
            for item in entries:
                link = site.local_link(item["link"]) if item.get("link") else None
                when = item.get("published")
                if (not link or not when or item.get("premium")
                        or not 0 <= time.time() - when.timestamp() <= FAST_KEEP + 300):
                    continue
                st = story(item["title"], link, image=item.get("image") or "", summary=item.get("summary"),
                           published=when)
                st["lead_image"] = st["image"]
                stories.append(st)
            with self.lock:
                old = {st["link"] for st in self.items.get(slug) or []}
                if any(st["link"] not in old for st in stories):
                    changed = True
                self.items[slug] = stories
        return changed

    def merge(self, site, front):
        """The front page plus a leading "Just in" section of feed stories it doesn't have yet."""
        with self.lock:
            extra = list(self.items.get(site.slug) or [])
        if not extra or not front:
            return front
        links, titles = set(), set()
        for _, stories in front.get("sections") or []:
            for st in stories:
                links.add(st["link"].rstrip("/"))
                titles.add(_title_key(st["title"]))
        newer = [st for st in extra if st["link"].rstrip("/") not in links and _title_key(st["title"]) not in titles]
        if not newer:
            return front
        newer.sort(key=lambda st: -st["published"].timestamp())
        return dict(front, sections=[("Just in", newer)] + list(front.get("sections") or []))


# --------------------------------------------------------------------------- drawing

def render_latest(items, minutes, newest_ts):
    parts = [LATEST_CSS, '<h1 class="lh">Latest</h1>', fresh_bar(minutes, "/latest"),
             '<p class="lnote">The newest stories from every outlet, newest first.</p>']
    if not items:
        parts.append('<p class="err">Nothing yet. Pull to refresh.</p>')
    parts.append('<div class="llist">' + "".join(feed_item(site, st) for site, st in items) + "</div>")
    parts.append(NEW_PILL_JS.replace("__SINCE__", str(newest_ts or 0)))
    return page_html(None, "Latest · News Lite", "".join(parts), back=True, back_to="/")


LATEST_CSS = """<style>
.lh{font-size:24px;margin:16px 0 6px}
.lnote{color:var(--muted);font-size:14px;margin:4px 0 10px}
.newpill{position:fixed;left:50%;top:64px;z-index:50;transform:translateX(-50%);padding:9px 16px;border:0;border-radius:20px;
 background:var(--accent);color:#fff;font:600 14.5px/1 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
 box-shadow:0 2px 10px rgba(0,0,0,.25);cursor:pointer}
.newpill[hidden]{display:none}
</style>"""

# Every minute while the page is on screen, ask how many stories are newer than the newest one on it; when
# there are some, show a pill that scrolls to the top and reloads.
NEW_PILL_JS = """<button type="button" class="newpill" hidden></button><script>(function(){
var since=__SINCE__,pill=document.querySelector('.newpill'),busy=false;
function check(){if(busy||!since||document.visibilityState!=='visible')return;busy=true;
 fetch('/newcount?since='+since,{credentials:'same-origin',cache:'no-store'}).then(function(r){return r.ok?r.text():'0'})
 .then(function(t){var n=parseInt(t,10)||0;if(n>0){pill.textContent='↑ '+(n>=99?'99+':n)+' new '+(n==1?'story':'stories');pill.hidden=false}})
 .catch(function(){}).then(function(){busy=false})}
pill.addEventListener('click',function(){pill.hidden=true;scrollTo(0,0);location.reload()});
setInterval(check,60000);
document.addEventListener('visibilitychange',function(){if(document.visibilityState==='visible')check()});
addEventListener('pageshow',function(e){if(e.persisted)check()});
})()</script>"""
