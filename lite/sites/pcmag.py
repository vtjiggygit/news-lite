"""PCMag, read from its server-rendered pages. Recommendations are its "Recommended by Our Editors" box.
"Best X" picks and deals pages are readable but kept off the front page, like CNET's."""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, Site, clean_html, ld_json, link_stories, parse_time, plain_text

ORIGIN = "https://www.pcmag.com"
# Stories: /<kind>/<slug>
ARTICLE_PATH = re.compile(r"/(?:news|reviews|opinions|explainers|how-to|comparisons|articles|picks|deals)/[a-z0-9-]{8,}")
OFF_FRONT = re.compile(r"/read/(?:picks|deals)/|(?:^|[/-])(?:deals?|sale|prime-day|coupons?|discount)(?:[/-]|$)")
KINDS = {"news": "News", "reviews": "Review", "opinions": "Opinion", "explainers": "Explainer", "how-to": "How-to",
         "comparisons": "Comparison", "articles": "Feature", "picks": "Best picks", "deals": "Deals"}
# Deal/offer boxes, product cards, newsletter and membership prompts, video players
BODY_DROP = ["[class*=offers]", "[class*=product-card]", "[class*=newsletter]", "[class*=video]", "[class*=jwplayer]",
             "[class*=commerce]", "[class*=pricing]", "[class*=buy-button]", "[class*=membership]", "[data-module=offers]",
             "[data-parent-group=author-bio]"]  # the author box: bio and "More from <author>" links
JUNK = re.compile(r"(?i)^(?:get our best stories|sign up for|like what you're reading|"
                  r"this newsletter may contain advertising|by clicking sign me up)|"
                  r"delivered right to your inbox\? sign up")  # the newsletter pitch ending authors' bios
RELATED_LIMIT = 8


def kind_of(path):
    return KINDS.get(path.strip("/").split("/")[0], "")


class PcMag(Site):
    key = "pcmag"
    slug = "pcmag"
    name = "PCMag"
    brand = "PCMag"
    tagline = "Tech news, reviews and how-tos"
    accent = "#d71920"
    origin = ORIGIN
    group = "Tech"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(ORIGIN, url or ""))
        if parts.netloc in ("www.pcmag.com", "pcmag.com") and ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(ORIGIN + "/")[1], "lxml")
        skip = soup.find_all(["nav", "footer", "header"])
        stories = [st for st in link_stories(soup.body or soup, self.local_link, skip=skip, base=ORIGIN)
                   if not OFF_FRONT.search(st["link"])]
        for st in stories:
            st["kicker"] = kind_of(st["link"].split("/read", 1)[1])
        return {"sections": [(n, s) for n, s in (("Latest", stories[:25]), ("More stories", stories[25:])) if s]}

    def article(self, path):
        final_url, page = self.fetcher.get(ORIGIN + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "OpinionNewsArticle", "Article", "Review", "BlogPosting"})
        body = soup.select_one("#article") or soup.select_one("article.rich-text")
        if not ld or body is None or len(body.get_text(strip=True)) < 200:
            raise NotAnArticle(path)
        # The editors' recommendations sit inside the body; show them under the article instead.
        heading = next((h for h in body.find_all(["h2", "h3"]) if "Recommended by Our Editors" in h.get_text()), None)
        recommended = heading.parent.extract() if heading else None
        authors = ld.get("author") or []
        authors = [authors] if isinstance(authors, dict) else authors
        image = ld.get("image")
        image = image[0] if isinstance(image, list) and image else image
        image = image.get("url") if isinstance(image, dict) else image
        return {
            "title": plain_text(ld.get("headline")),
            "dek": plain_text(ld.get("description")),
            "byline": ", ".join(plain_text(a.get("name")) for a in authors if isinstance(a, dict) and a.get("name")),
            "published": parse_time(ld.get("datePublished")),
            "image": image if isinstance(image, str) and image.startswith("https://") else "",
            "caption": "",
            "body": clean_html(body, ORIGIN, self.local_link, drop=BODY_DROP, junk_text=JUNK),
            "source": final_url,
            "kicker": kind_of(path),
            "related": self.related(recommended, path),
        }

    def related(self, box, path):
        if box is None:
            return []
        here = self.local_link(ORIGIN + path)
        stories = [st for st in link_stories(box, self.local_link, min_title=15, base=ORIGIN) if st["link"] != here]
        return [("Recommended by Our Editors", stories[:RELATED_LIMIT])] if stories else []
