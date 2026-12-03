"""Outlets built on the WordPress reader (lite/sites/wordpress.py)."""

import re
import urllib.parse

from bs4 import BeautifulSoup

from lite.core import NotAnArticle, clean_html, ld_json, link_stories, plain_text
from lite.sites.finance import HtmlOutlet, ld_fields
from lite.sites.wordpress import WordPress, page_author

# Deal round-ups and "on sale" posts are readable but kept off front pages, like CNET's.
DEALS = re.compile(r"/read/(?:[^/]+/)*(?:deals?-|[^/]*-(?:deals?|on-sale|sale)(?:-|/|$))")


class NineToFiveGoogle(WordPress):
    key = "9to5google"
    slug = "9to5google"
    name = "9to5Google"
    brand = "9to5Google"
    tagline = "Google, Pixel and Android news"
    accent = "#2e7d32"
    origin = "https://9to5google.com"
    group = "Tech"
    front_skip = DEALS
    body_drop = ["[class*=ninetofive-toys]", "[class*=post-deals]"]
    junk_text = re.compile(r"(?i)^(?:ftc: we use income earning|add 9to5google to your google news|"
                           r"you.re reading 9to5google|check out 9to5google on youtube)|is the tech newsletter that")


class FrequentMiler(WordPress):
    key = "frequentmiler"
    slug = "frequentmiler"
    name = "Frequent Miler"
    brand = "Frequent Miler"
    tagline = "Points, miles and credit card strategy"
    accent = "#1f6f8b"
    origin = "https://frequentmiler.com"
    group = "Points & travel"
    not_posts = frozenset({"best-offers", "best-credit-card-offers", "go", "resources", "podcast"})
    # Card-offer boxes ("BObox"), which sit inside TablePress tables headed "Card Offer and Details".
    body_drop = ["table:has(.BObox)", ".BObox", "[class*=card-offer]", "[class*=offer-box]", "[class*=apply]",
                 ".wp-block-buttons"]
    junk_text = re.compile(r"(?i)^(?:advertiser disclosure|editorial note|the offers? (?:mentioned )?(?:below|above)|"
                           r"frequent miler (?:earns|may earn)|hat tip|subscribe and follow|music credit|"
                           r"visit https://frequentmiler\.com/subscribe)")
    related_selector = ".td_block_related_posts"


class ThriftyTraveler(HtmlOutlet):
    """Read from its pages (its WordPress API and RSS feed were switched off in October 2026). Not listed for
    now: most of its pages now answer automated requests with a bot challenge, which isn't worked around."""
    key = "thriftytraveler"
    slug = "thrifty"
    name = "Thrifty Traveler"
    brand = "Thrifty Traveler"
    tagline = "Flight deals and points news"
    accent = "#e8562a"
    origin = "https://thriftytraveler.com"
    group = "Points & travel"
    # Posts: /<section>[/<subsection>]/<slug>/ (news, deals, guides, reviews; not the newsletter digests)
    article_path = re.compile(r"/(?:news|deals|guides|reviews|podcasts)(?:/[a-z0-9-]+)?/[a-z0-9]+(?:-[a-z0-9]+)+/?")
    BODY_DROP = [".sh-quidget-markup", "[class*=card-offer]", "[class*=apply]", ".wp-block-buttons",
                 "[class*=premium-cta]", "[class*=upsell]", ".related-content", "[class*=comment]"]
    JUNK = re.compile(r"(?i)^(?:read (?:our|more):|learn more about thrifty traveler premium|"
                      r"get (?:alerts|deals) like this|sign up for thrifty traveler premium|want to get (?:deals|alerts))")

    def front(self):
        soup = BeautifulSoup(self.fetcher.get(self.origin + "/")[1], "lxml")
        stories = [st for st in link_stories(soup.body or soup, self.local_link, skip=soup.find_all(["nav", "footer"]),
                                             base=self.origin) if not DEALS.search(st["link"])]
        return {"sections": [("Latest", stories)]} if stories else {"sections": []}

    def article(self, path):
        final_url, page = self.fetcher.get(self.origin + path)
        soup = BeautifulSoup(page, "lxml")
        ld = ld_json(soup, {"NewsArticle", "Article", "BlogPosting"})
        body = max(soup.select("div.post-content"), key=lambda el: len(el.get_text(strip=True)), default=None)
        if not ld or body is None or len(body.get_text(strip=True)) < 200:
            raise NotAnArticle(path)
        related = soup.select(".related-content")
        here = self.local_link(self.origin + path)
        rel = [st for st in link_stories(related[0], self.local_link, min_title=15, base=self.origin)
               if st["link"] != here] if related else []
        byline, published, image = ld_fields(ld)
        return {
            "title": plain_text(ld.get("headline")) or plain_text(str(soup.find("h1") or "")),
            "dek": plain_text(ld.get("description")),
            "byline": byline,
            "published": published,
            "image": image,
            "caption": "",
            "body": clean_html(body, self.origin, self.local_link, drop=self.BODY_DROP, junk_text=self.JUNK),
            "source": final_url,
            "kicker": "",
            "related": [("Related", rel[:8])] if rel else [],
        }

class ViewFromTheWing(WordPress):
    key = "viewfromthewing"
    slug = "vftw"
    name = "View from the Wing"
    brand = "View from the Wing"
    tagline = "Gary Leff on airlines, hotels and miles"
    accent = "#8a2432"
    origin = "https://viewfromthewing.com"
    group = "Points & travel"
    not_posts = frozenset({"go", "best-credit-card-offers", "credit-cards"})
    body_drop = ["[class*=card-offer]", "[class*=offer-box]", "[class*=apply]", ".wp-block-buttons",
                 "[class*=vftw-cta]"]
    junk_text = re.compile(r"(?i)^(?:advertiser disclosure|editorial note:|disclosure:)")


class BoardingArea(WordPress):
    key = "boardingarea"
    slug = "boardingarea"
    name = "BoardingArea"
    brand = "BoardingArea"
    tagline = "Frequent-flyer news and reviews"
    accent = "#00607a"
    origin = "https://boardingarea.com"
    group = "Points & travel"
    not_posts = frozenset({"blogs", "go", "post-topic", "region", "credit-cards"})
    body_drop = ["[class*=card-offer]", "[class*=apply]", ".wp-block-buttons", ".sharethis-inline-share-buttons"]
    front_count = 40  # about a quarter are the Portuguese and Spanish blogs, which are left out

    # Since mid-October 2026 the site's own posts have stopped; its front page is the network's member-blog
    # posts, copied in full as the "blog-post" type and linked as /?blog-post=<slug>.
    @property
    def api(self):
        return self.origin + "/wp-json/wp/v2/blog-post"

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        slug = urllib.parse.parse_qs(parts.query).get("blog-post", [""])[0]
        if parts.netloc in self.hosts and re.fullmatch(r"[a-z0-9-]+", slug):
            return f"/blog-post/{slug}"
        return None

    def original(self, source_path):
        return f"{self.origin}/?blog-post={source_path.removeprefix('/blog-post/').strip('/')}"

    def post_byline(self, post):
        return plain_text((post.get("feed") or {}).get("title"))  # the member blog it came from

    def post_story(self, post, image_size="medium"):
        if (post.get("feed") or {}).get("intl"):
            return None  # the Portuguese and Spanish member blogs
        st = super().post_story(post, image_size)
        if st:
            st["kicker"] = st["kicker"] or self.post_byline(post)
        return st


class PcWorld(WordPress):
    key = "pcworld"
    slug = "pcworld"
    name = "PCWorld"
    brand = "PCWorld"
    tagline = "PC news, reviews and advice"
    accent = "#cf2030"
    origin = "https://www.pcworld.com"
    group = "Tech"
    front_count = 40  # deal posts are kept off the front page, and some weeks they're most of the newest
    front_embed = "wp:featuredmedia"  # PCWorld's API is slow; authors and categories would double the wait
    # Posts live at /article/<id>/<slug>.html
    ARTICLE_PATH = re.compile(r"/article/\d+/[a-z0-9-]+\.html")
    front_skip = re.compile(r"(?:^|[/-])(?:deals?|sale|best|coupons?|discount|prime-day)(?:[/-]|\.html|$)")
    # Foundry's product boxes ("Price When Reviewed", "Best Prices Today"), deal widgets and newsletter boxes
    body_drop = ["[class*=product-widget]", "[class*=product-chiclet]", "[class*=wp-block-product]",
                 "[class*=review-best-price]", "[class*=price-comparison]", "[class*=deal]", "[class*=newsletter]",
                 "[class*=jwplayer]", "[class*=video]", ".wp-block-buttons"]
    junk_text = re.compile(r"(?i)^(?:price when reviewed|best prices today|subscribe to (?:our|the) .*newsletter|"
                           r"this story originally appeared|further reading:)|be sure to subscribe to our")

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in ("www.pcworld.com", "pcworld.com") and self.ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def post_slug(self, path):
        return path.rstrip("/").rsplit("/", 1)[-1].removesuffix(".html")

    def prepare_content(self, content):
        # Posts are wrapped in a "for-toc" column (it hosts the table of contents), which the cleaner
        # would otherwise drop along with the whole post as a table of contents.
        return content.replace(" for-toc", "")


class WallSt247(WordPress):
    key = "247wallst"
    slug = "247wallst"
    name = "24/7 Wall St."
    brand = "24/7 Wall St."
    tagline = "Investing, ETFs and personal finance"
    accent = "#b5121b"
    origin = "https://247wallst.com"
    group = "Finance"
    front_skip = DEALS
    body_drop = ["[class*=sponsored]", "[class*=promo]", "[class*=newsletter]", "[class*=offer]", "[class*=ad-]",
                 "[class*=smartasset]", ".wp-block-buttons"]
    junk_text = re.compile(r"(?i)^(?:sponsored:|the post .* appeared first|get our free|"
                           r"want to retire early|take this quiz|find a qualified financial advisor|"
                           r"\(sponsor\)|data sources:)")


class TechCrunch(WordPress):
    key = "techcrunch"
    slug = "techcrunch"
    name = "TechCrunch"
    brand = "TechCrunch"
    tagline = "Startups, venture capital and big tech"
    accent = "#0a9e01"
    origin = "https://techcrunch.com"
    group = "Tech"
    not_posts = frozenset({"events", "podcasts", "video", "storyline", "newsletters"})
    front_skip = DEALS
    front_embed = "wp:featuredmedia"  # its API is slow with authors and categories pulled in too
    body_drop = ["[class*=newsletter]", "[class*=event-promo]", "[class*=marketing]", ".wp-block-buttons"]
    junk_text = re.compile(r"(?i)^(?:techcrunch event|save up to|register now|join us at|sign up for)")


class NineToFiveMac(WordPress):
    key = "9to5mac"
    slug = "9to5mac"
    name = "9to5Mac"
    brand = "9to5Mac"
    tagline = "Apple, iPhone and Mac news"
    accent = "#1d6fbd"
    origin = "https://9to5mac.com"
    group = "Tech"
    front_skip = DEALS
    body_drop = NineToFiveGoogle.body_drop + ["[class*=ninetofive-mac-toys]"]
    junk_text = re.compile(r"(?i)^(?:ftc: we use income earning|add 9to5mac to your google news|"
                           r"you.re reading 9to5mac|check out 9to5mac on youtube|9to5mac is brought to you by)"
                           r"|is the tech newsletter that")


class Electrek(WordPress):
    key = "electrek"
    slug = "electrek"
    name = "Electrek"
    brand = "Electrek"
    tagline = "Electric cars, e-bikes and clean energy"
    accent = "#00965e"
    origin = "https://electrek.co"
    group = "Tech"
    front_skip = DEALS
    body_drop = NineToFiveGoogle.body_drop + ["[class*=green-deals]"]
    junk_text = re.compile(r"(?i)^(?:ftc: we use income earning|add electrek to your google news|"
                           r"you.re reading electrek|check out electrek on youtube|if you live in an area that)")


class TheHill(WordPress):
    """Its pages turn readers away, but its WordPress API is open, and that is all the reader needs."""
    key = "thehill"
    slug = "thehill"
    name = "The Hill"
    brand = "The Hill"
    tagline = "Politics and policy from Washington"
    accent = "#0f3d6e"
    origin = "https://thehill.com"
    group = "News"
    not_posts = frozenset({"video", "people", "hilltv", "newsletter-signup", "resources", "lists"})
    body_drop = ["[class*=newsletter]", "[class*=related]", "[class*=video]", ".wp-block-buttons"]
    junk_text = re.compile(r"(?i)^(?:copyright \d{4} nexstar|for the latest news, weather|"
                           r"the views expressed by contributors)")


class Quanta(WordPress):
    key = "quanta"
    slug = "quanta"
    name = "Quanta Magazine"
    brand = "Quanta"
    tagline = "Math, physics, biology and computer science"
    accent = "#cc3333"
    origin = "https://www.quantamagazine.org"
    group = "Science"
    junk_text = re.compile(r"(?i)^(?:get highlights of the most important news|sign up for)")

    def article(self, path):
        # Its API leaves the post's text empty (it's built from custom blocks), so the text comes from the page.
        a = super().article(path)
        if len(plain_text(a["body"])) < 200:
            soup = BeautifulSoup(self.fetcher.get(a["source"])[1], "lxml")
            a["body"] = "".join(clean_html(block, self.origin, self.local_link, junk_text=self.junk_text)
                                for block in soup.select(".post__content")
                                if not block.find_parent(class_="post__content"))  # blocks nest; outer ones only
            a["byline"] = a["byline"] or page_author(soup)
        if len(plain_text(a["body"])) < 200:
            raise NotAnArticle(path)
        return a


class DoctorOfCredit(WordPress):
    key = "doctorofcredit"
    slug = "doc"
    name = "Doctor of Credit"
    brand = "Doctor of Credit"
    tagline = "Bank bonuses, credit card deals and points"
    accent = "#2b6e3f"
    origin = "https://www.doctorofcredit.com"
    group = "Points & travel"
    not_posts = frozenset({"best-current-credit-card-sign-up-bonuses", "best-bank-account-bonuses", "go"})
    body_drop = ["[class*=card-offer]", "[class*=apply]", ".wp-block-buttons", "[class*=sharedaddy]"]
    junk_text = re.compile(r"(?i)^(?:hat tip to|view the discussion thread|advertiser disclosure)")


class GeekWire(WordPress):
    key = "geekwire"
    slug = "geekwire"
    name = "GeekWire"
    brand = "GeekWire"
    tagline = "Seattle and Pacific Northwest tech news"
    accent = "#00698f"
    origin = "https://www.geekwire.com"
    group = "Seattle"
    not_posts = frozenset({"events", "jobs", "podcasts", "sponsor", "newsletters", "calendar"})
    body_drop = ["[class*=newsletter]", "[class*=sponsor]", ".wp-block-buttons", "[class*=gw-ad]"]
    junk_text = re.compile(r"(?i)^(?:related:|subscribe to geekwire|sign up for)")

    def __init__(self):
        super().__init__()
        self.fetcher.timeout = 45  # its API takes 10-30 s to find a post by slug


class MyNorthwest(WordPress):
    key = "mynorthwest"
    slug = "mynorthwest"
    name = "MyNorthwest"
    brand = "MyNorthwest"
    tagline = "Seattle news from KIRO Newsradio"
    accent = "#b01e23"
    origin = "https://mynorthwest.com"
    group = "Seattle"
    # Stories: /<section>/<slug>/<id>
    ARTICLE_PATH = re.compile(r"/[a-z0-9-]+/[a-z0-9]+(?:-[a-z0-9]+)+/\d+/?")
    not_posts = frozenset({"listen", "shows", "contests", "sponsored"})
    body_drop = ["[class*=newsletter]", "[class*=related]", ".wp-block-buttons"]
    junk_text = re.compile(r"(?i)^(?:read more|listen to|follow .* on (?:x|twitter))")

    def read_path(self, url):
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc in self.hosts and self.ARTICLE_PATH.fullmatch(parts.path):
            return parts.path
        return None

    def post_slug(self, path):
        return [s for s in path.split("/") if s][-2]
