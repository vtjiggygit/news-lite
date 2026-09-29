"""Outlets built on the WordPress reader (lite/sites/wordpress.py)."""

import re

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
