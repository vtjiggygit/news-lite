"""Reading RSS 2.0 and Atom feeds into story fields, for outlets whose front page comes from their feeds."""

import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from lite.core import parse_time, plain_text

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


def feed_items(xml):
    """[{"title", "link", "summary", "published", "image", "author", "categories"}] from an RSS or Atom feed."""
    root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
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
                      "categories": [c.text for c in item.findall("category") if c.text]})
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
