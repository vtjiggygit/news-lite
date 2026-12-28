"""Reading RSS 2.0 and Atom feeds into story fields, for outlets whose front page comes from their feeds."""

import html
import html.entities
import re
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from xml.parsers import expat

from lite.core import NotAvailable, parse_time, plain_text

# Answers a bot wall (Akamai, Cloudflare) gives our server; the outlet's feed may still be served openly.
BLOCKED = (401, 403, 429)

NS = {"content": "http://purl.org/rss/1.0/modules/content/", "dc": "http://purl.org/dc/elements/1.1/",
      "media": "http://search.yahoo.com/mrss/", "atom": "http://www.w3.org/2005/Atom"}
IMG = re.compile(r"<img[^>]+src=[\"'](https://(?![^\"']*(?:tracking|pixel|/1x1))[^\"']+)")  # not tracking pixels


def _when(text):
    if not text:
        return None
    try:
        return parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return parse_time(text)


HTML_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
BARE_AMP = re.compile(r"&(?!#[0-9]+;|#[xX][0-9a-fA-F]+;|[A-Za-z][A-Za-z0-9]*;)")
XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}


def _numeric_entities(xml):
    """HTML named entities ("&ntilde;", which Business Standard's feed uses) as numeric references, which XML
    knows; an unknown name is escaped so it shows as text. So is a bare "&" (BS's Markets feed, 2026-12-16:
    "wire & cable stocks" in a <media:title>)."""
    def fix(m):
        name = m.group(1)
        if name in XML_ENTITIES:
            return m.group(0)
        code = html.entities.name2codepoint.get(name)
        return f"&#{code};" if code else f"&amp;{name};"
    return HTML_ENTITY.sub(fix, BARE_AMP.sub("&amp;", xml))


JUNK_AFTER_END = expat.errors.codes[expat.errors.XML_ERROR_JUNK_AFTER_DOC_ELEMENT]


def _feed_root(data):
    """The feed's root element. Whatever follows its closing tag is ignored: from 2026-12-22 Scroll.in's feed came
    with extra content there, which failed the whole outlet."""
    builder = ET.TreeBuilder()
    parser = ET.XMLParser(target=builder)
    try:
        parser.feed(data)
        return parser.close()
    except ET.ParseError as exc:
        if exc.code != JUNK_AFTER_END:
            raise
        return builder.close()  # the feed itself was read in full before the extra content


def feed_items(xml):
    """[{"title", "link", "summary", "published", "image", "author", "categories", "premium"}] from an RSS or Atom
    feed ("premium": an RSS item the feed marks as for subscribers)."""
    data = xml.encode("utf-8") if isinstance(xml, str) else xml
    try:
        root = _feed_root(data)
    except ET.ParseError:  # a feed using HTML entities XML doesn't define
        text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
        root = _feed_root(_numeric_entities(text).encode("utf-8"))
    items = []
    for item in root.iter("item"):
        content = item.findtext("content:encoded", namespaces=NS) or ""
        # The first media element with a URL (Wired's feed has an empty <media:content/> before its thumbnail)
        group = item.find("media:group", NS)
        media = next((m for m in [*item.findall("media:content", NS), *item.findall("media:thumbnail", NS),
                                  *(group.findall("media:content", NS) if group is not None else [])]
                      if m.get("url")), None)
        enclosure = item.find("enclosure")
        image = ((media.get("url") if media is not None else "")
                 or (enclosure.get("url") if enclosure is not None and "image" in (enclosure.get("type") or "image") else "")
                 or (IMG.search(content).group(1) if IMG.search(content) else ""))
        image = image or (item.findtext("image") or "").strip()  # CBS News: a plain <image> URL
        description = item.findtext("description") or ""
        if not image and IMG.search(description):
            image = IMG.search(description).group(1)
        items.append({"title": plain_text(item.findtext("title")), "link": (item.findtext("link") or "").strip(),
                      "summary": plain_text(description)[:400], "published": _when(item.findtext("pubDate")
                                                                                 or item.findtext("dc:date", namespaces=NS)),
                      "image": image or "", "author": plain_text(item.findtext("dc:creator", namespaces=NS) or ""),
                      "categories": [c.text for c in item.findall("category") if c.text],
                      # Business Standard marks subscriber stories <bs:premium>true</bs:premium>
                      "premium": any(el.tag.rsplit("}", 1)[-1].lower() == "premium"
                                     and (el.text or "").strip().lower() == "true" for el in item)})
    for entry in root.iter("{http://www.w3.org/2005/Atom}entry"):
        link = entry.find("atom:link[@rel='alternate']", NS) or entry.find("atom:link", NS)
        content = entry.findtext("atom:content", namespaces=NS) or ""
        summary = entry.findtext("atom:summary", namespaces=NS) or content
        thumb = entry.find("media:thumbnail", NS)
        found = IMG.search(summary) or IMG.search(content)
        items.append({"title": plain_text(entry.findtext("atom:title", namespaces=NS)),
                      "link": link.get("href") if link is not None else "",
                      "summary": plain_text(summary)[:400],
                      "published": parse_time(entry.findtext("atom:published", namespaces=NS)
                                              or entry.findtext("atom:updated", namespaces=NS)),
                      "image": thumb.get("url") if thumb is not None else (found.group(1) if found else ""),
                      "author": plain_text(entry.findtext("atom:author/atom:name", namespaces=NS) or ""),
                      "categories": [c.get("term") for c in entry.findall("atom:category", NS) if c.get("term")]})
    return items


def blocked_summary(site, path, item):
    """The article page for a story whose outlet blocks our server's page requests (NDTV's and France 24's Akamai
    sometimes answer this IP with 403): the summary its feed gave, with the original linked under it. Without a
    known feed item, the page just says so and links to the original."""
    host = urllib.parse.urlsplit(site.origin).netloc.removeprefix("www.")
    if not item or not item.get("summary"):
        raise NotAvailable(f"{host} isn't letting News Lite read its pages right now, so this story opens there.")
    return {
        "title": item["title"],
        "dek": "",
        "byline": item.get("author") or "",
        "published": item.get("published"),
        "image": item.get("image") or "",
        "caption": "",
        "body": (f"<p>{html.escape(item['summary'])}</p>"
                 f"<p><em>{html.escape(host)} isn't letting News Lite read its pages right now, so this is the "
                 f"summary from its feed. The full story is on its site.</em></p>"),
        "source": site.original(path),
        "kicker": (item.get("categories") or [""])[0] or "",
        "related": [],
    }


def get_page(site, path, listed):
    """(final URL, page) for an article, or the blocked_summary() article dict when the outlet blocks us."""
    try:
        return site.fetcher.get(site.original(path))
    except urllib.error.HTTPError as exc:
        if exc.code not in BLOCKED:
            raise
        return None, blocked_summary(site, path, listed.get(site.local_link(site.original(path))))
