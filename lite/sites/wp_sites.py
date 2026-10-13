"""Outlets built on the WordPress reader (lite/sites/wordpress.py)."""

import re
import urllib.parse

from lite.sites.wordpress import WordPress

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


class ThriftyTraveler(WordPress):
    key = "thriftytraveler"
    slug = "thrifty"
    name = "Thrifty Traveler"
    brand = "Thrifty Traveler"
    tagline = "Flight deals and points news"
    accent = "#e8562a"
    origin = "https://thriftytraveler.com"
    group = "Points & travel"
    not_posts = frozenset({"premium", "credit-cards", "go", "guides-index", "podcast", "shop"})
    front_skip = re.compile(r"/read/newsletters/")  # emailed digests of the posts already on the list
    body_drop = [".sh-quidget-markup", "[class*=card-offer]", "[class*=apply]", ".wp-block-buttons",
                 "[class*=premium-cta]", "[class*=upsell]"]
    junk_text = re.compile(r"(?i)^(?:read (?:our|more):|learn more about thrifty traveler premium|"
                           r"get (?:alerts|deals) like this|sign up for thrifty traveler premium|"
                           r"want to get (?:deals|alerts))")
    related_selector = ".related-content"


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
    body_drop = ["[class*=card-offer]", "[class*=apply]", ".wp-block-buttons"]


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
