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
