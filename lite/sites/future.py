"""Future plc sites read with the Tom's Hardware reader (lite/sites/tomshardware.py): Space.com, Live Science
and Kiplinger. Their articles live at /<section>[/<subsection>...]/<slug>; tag pages and hubs aren't articles."""

import re

from lite.sites.tomshardware import FuturePlc

ARTICLE_PATH = re.compile(r"/(?!tag/|author/|live/|coupons|premium|membership|newsletter)[a-z0-9-]+(?:/[a-z0-9-]+)*"
                          r"/[a-z0-9]+(?:-[a-z0-9]+){4,}(?:\.html)?|/\d+-[a-z0-9-]+\.html")


class SpaceCom(FuturePlc):
    key = "space"
    slug = "space"
    name = "Space.com"
    brand = "Space.com"
    tagline = "Spaceflight, astronomy and night-sky news"
    accent = "#1c3f94"
    origin = "https://www.space.com"
    group = "Science"
    article_path = ARTICLE_PATH


class LiveScience(FuturePlc):
    key = "livescience"
    slug = "livescience"
    name = "Live Science"
    brand = "Live Science"
    tagline = "Science news, from archaeology to the brain"
    accent = "#00838f"
    origin = "https://www.livescience.com"
    group = "Science"
    article_path = ARTICLE_PATH


class Kiplinger(FuturePlc):
    key = "kiplinger"
    slug = "kiplinger"
    name = "Kiplinger"
    brand = "Kiplinger"
    tagline = "Personal finance, taxes and retirement"
    accent = "#1a5276"
    origin = "https://www.kiplinger.com"
    group = "Finance"
    article_path = ARTICLE_PATH
    # Magazine subscription pitches written as ordinary paragraphs
    junk = re.compile(r"(?i)^(?:become a smarter, better informed investor|note: this item first appeared in kiplinger|"
                      r"subscribe to kiplinger|sign up for kiplinger|looking for more timely)|subscribe from just \$")
