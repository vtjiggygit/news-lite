"""Tech and science outlets added on 2026-11-19, behind the "More outlets" switch. Most are read with the
feed-and-page reader (lite/sites/reader.py); TechRadar, Android Central and Windows Central are Future plc sites,
read like Tom's Hardware."""

import re

from lite.sites.future import ARTICLE_PATH as FUTURE_PATH
from lite.sites.reader import DEALS, FeedReader
from lite.sites.tomshardware import FuturePlc

# ------------------------------------------------------------------------------------------------ Tech


class Wired(FeedReader):
    key = "wired"
    slug = "wired"
    name = "Wired"
    brand = "Wired"
    tagline = "Tech, science and culture"
    accent = "#1a1a1a"
    origin = "https://www.wired.com"
    group = "Tech"
    feeds = [("Latest", "https://www.wired.com/feed/rss")]
    article_path = re.compile(r"/story/[a-z0-9-]+/?")
    # Deals, and the shopping guides ("best-...", "...-gifts-2026"), like CNET's "best X" roundups
    front_skip = re.compile(DEALS.pattern + r"|/story/best-|gifts?-(?:for-|guide|\d{4})", re.I)
    body_selector = "div.body__inner-container"
    body_drop = ["[class*=newsletter]", "[class*=Newsletter]", "[class*=product-card]", "[class*=ProductCard]",
                 "[class*=affiliate]", "[class*=callout]", "[class*=related]", "[class*=Related]"]
    junk_text = re.compile(r"(?i)^(?:get (?:the|our) .* newsletter|if you buy something using links|"
                           r"let us know what you think|you might also like|this is an edition of the)|"
                           r"power up with unlimited access to wired")


class Mashable(FeedReader):
    key = "mashable"
    slug = "mashable"
    name = "Mashable"
    brand = "Mashable"
    tagline = "Tech, culture and entertainment"
    accent = "#00aeef"
    origin = "https://mashable.com"
    group = "Tech"
    feeds = [("Latest", "https://mashable.com/feeds/rss/all")]
    article_path = re.compile(r"/(?:article|tech|life|entertainment|science|culture|social-good|video)/[a-z0-9-]+")
    front_skip = re.compile(DEALS.pattern + r"|/video/|-deal-|-sale-|discount-code|promo-code|-for-\$\d", re.I)
    body_selector = "#article"
    body_drop = ["section.invisible", "[class*=newsletter]", "[class*=product]", "[class*=ad-unit]", "[class*=video]", "[class*=related]",
                 "[class*=commerce]"]
    junk_text = re.compile(r"(?i)^(?:topics$|mashable is a global|this article reflects the opinion)|sign up for mashable")


class Gizmodo(FeedReader):
    key = "gizmodo"
    slug = "gizmodo"
    name = "Gizmodo"
    brand = "Gizmodo"
    tagline = "Tech, science and culture"
    accent = "#1a1a1a"
    origin = "https://gizmodo.com"
    group = "Tech"
    feeds = [("Latest", "https://gizmodo.com/feed")]
    article_path = re.compile(r"/[a-z0-9]+(?:-[a-z0-9]+)+-\d{7,}")
    front_skip = re.compile(DEALS.pattern + r"|-price-\d", re.I)
    body_selector = "div.entry-content"
    body_drop = ["div.not-prose", "[class*=newsletter]", "[class*=product]", "[class*=commerce]", "[class*=related]",
                 "[class*=ad-]"]  # not-prose: newsletter and product boxes set apart from the text
    junk_text = re.compile(r"(?i)^(?:see (?:at|on) amazon|see price at|explore more on these topics)")


class AndroidAuthority(FeedReader):
    key = "androidauthority"
    slug = "androidauthority"
    name = "Android Authority"
    brand = "Android Authority"
    tagline = "Android phones, apps and Google news"
    accent = "#00d49f"
    origin = "https://www.androidauthority.com"
    group = "Tech"
    feeds = [("Latest", "https://www.androidauthority.com/feed/")]
    per_section = 30
    article_path = re.compile(r"/[a-z0-9]+(?:-[a-z0-9]+)+-\d{6,}/?")
    front_skip = DEALS
    chunked = True  # its class names are build hashes, so the text is found by shape
    body_drop = ["[class*=newsletter]", "[class*=Newsletter]", "[class*=poll]", "[class*=Poll]", "[class*=product]",
                 "[class*=Product]", "[class*=related]", "[class*=Related]", "[class*=deal]", "[class*=Deal]",
                 "[class*=author]", "[class*=Author]", "[class*=comments]", "[class*=breadcrumb]"]
    junk_text = re.compile(r"(?i)^(?:got a tip\?|you might like|what do you think|follow android authority)")


class AndroidCentral(FuturePlc):
    extra = True
    key = "androidcentral"
    slug = "androidcentral"
    name = "Android Central"
    brand = "Android Central"
    tagline = "Android phones, Pixel and Galaxy news"
    accent = "#40b14d"
    origin = "https://www.androidcentral.com"
    group = "Tech"
    article_path = FUTURE_PATH


class WindowsCentral(FuturePlc):
    extra = True
    key = "windowscentral"
    slug = "windowscentral"
    name = "Windows Central"
    brand = "Windows Central"
    tagline = "Windows, Xbox and PC news"
    accent = "#0078d4"
    origin = "https://www.windowscentral.com"
    group = "Tech"
    article_path = FUTURE_PATH


class TechRadar(FuturePlc):
    extra = True
    key = "techradar"
    slug = "techradar"
    name = "TechRadar"
    brand = "TechRadar"
    tagline = "Tech news, reviews and buying advice"
    accent = "#1d3a6b"
    origin = "https://www.techradar.com"
    group = "Tech"
    article_path = FUTURE_PATH


class MacRumors(FeedReader):
    key = "macrumors"
    slug = "macrumors"
    name = "MacRumors"
    brand = "MacRumors"
    tagline = "Apple news and rumors"
    accent = "#2b6fbf"
    origin = "https://www.macrumors.com"
    group = "Tech"
    feeds = [("Latest", "https://feeds.macrumors.com/MacRumors-All")]
    article_path = re.compile(r"/\d{4}/\d\d/\d\d/[a-z0-9-]+/?")
    front_skip = DEALS
    body_selector = "div.js-content div[class*=ugc]"
    body_drop = ["[class*=related]", "[class*=Related]", "[class*=newsletter]", "[class*=tag]"]
    junk_text = re.compile(r"(?i)^(?:note: macrumors is an affiliate partner|related forum:|tag:|popular stories)")


class AppleInsider(FeedReader):
    key = "appleinsider"
    slug = "appleinsider"
    name = "AppleInsider"
    brand = "AppleInsider"
    tagline = "Apple news, reviews and rumors"
    accent = "#ce2b37"
    origin = "https://appleinsider.com"
    group = "Tech"
    feeds = [("Latest", "https://appleinsider.com/rss/news/")]
    article_path = re.compile(r"/articles/\d\d/\d\d/\d\d/[a-z0-9-]+")
    front_skip = re.compile(DEALS.pattern + r"|-deal-|-beats-amazon|-off-|-price-", re.I)
    body_selector = "div.article-body"
    body_drop = ["[class*=deal]", "[class*=price]", "[class*=newsletter]", "[class*=related]", "[class*=read-on]"]
    junk_text = re.compile(r"(?i)^(?:read on appleinsider|apple insider is supported by its audience|"
                           r"save .* with exclusive)")


class BleepingComputer(FeedReader):
    key = "bleepingcomputer"
    slug = "bleepingcomputer"
    name = "BleepingComputer"
    brand = "BleepingComputer"
    tagline = "Security, ransomware and Windows news"
    accent = "#1d4f91"
    origin = "https://www.bleepingcomputer.com"
    group = "Tech"
    feeds = [("Latest", "https://www.bleepingcomputer.com/feed/")]
    article_path = re.compile(r"/news/[a-z-]+/[a-z0-9-]+/?")
    front_skip = re.compile(DEALS.pattern + r"|/deals/|/sponsored/", re.I)
    body_selector = "div.articleBody"
    body_drop = ["[class*=cz-related]", "[class*=cz-news-title-left]", "[class*=article_section_header]",
                 "[class*=bc_latest_news]", "[class*=ia_ad]", ".cz-related-article-wrapp", "#bc-related"]
    junk_text = re.compile(r"(?i)^(?:related articles:|sponsored|join .* webinar)")


# ------------------------------------------------------------------------------------------------ Science


class ScienceDaily(FeedReader):
    key = "sciencedaily"
    slug = "sciencedaily"
    name = "ScienceDaily"
    brand = "ScienceDaily"
    tagline = "Research news from universities and labs"
    accent = "#004b8d"
    origin = "https://www.sciencedaily.com"
    group = "Science"
    feeds = [("Top science", "https://www.sciencedaily.com/rss/top/science.xml"),
             ("Latest", "https://www.sciencedaily.com/rss/all.xml")]
    article_path = re.compile(r"/releases/\d{4}/\d\d/\d+\.htm")
    body_selector = "#text"
    junk_text = re.compile(r"(?i)^(?:story source:|materials provided by|note: content may be edited)")


class PhysOrg(FeedReader):
    """Not listed (see lite/sites/__init__.py): it answered with 429s and 403s after a day of testing."""
    key = "physorg"
    slug = "physorg"
    name = "Phys.org"
    brand = "Phys.org"
    tagline = "Physics, earth and life science news"
    accent = "#1b5e98"
    origin = "https://phys.org"
    group = "Science"
    feeds = [("Latest", "https://phys.org/rss-feed/")]
    article_path = re.compile(r"/news/\d{4}-\d\d-[a-z0-9-]+\.html")
    body_selector = "div.article-main"
    body_drop = ["[class*=article-banner]", "[class*=article__info]", "[class*=d-print-none]", "[class*=ad-]",
                 "[class*=newsletter]", "[class*=journal]", "[class*=doi]"]
    junk_text = re.compile(r"(?i)^(?:more information:|journal information:|provided by|citation:|"
                           r"this document is subject to copyright|explore further)")


class Smithsonian(FeedReader):
    key = "smithsonian"
    slug = "smithsonian"
    name = "Smithsonian Magazine"
    brand = "Smithsonian"
    tagline = "History, science, art and travel"
    accent = "#a71930"
    origin = "https://www.smithsonianmag.com"
    group = "Science"
    feeds = [("Latest", "https://www.smithsonianmag.com/rss/latest_articles/"),
             ("Smart News", "https://www.smithsonianmag.com/rss/smart-news/")]
    article_path = re.compile(r"/[a-z0-9-]+/[a-z0-9-]+-\d{9}/?")
    body_selector = "div.articleLeft div.articleContent, div.articleLeft article"
    body_drop = ["[class*=newsletter]", "[class*=related]", "[class*=tag]", "[class*=byline]", "[class*=promo]",
                 "[class*=ad-]", "[class*=filed-under]", "[class*=social]"]
    junk_text = re.compile(r"(?i)^(?:get the latest .* stories in your inbox|filed under:|"
                           r"a note to our readers|recommended videos)")


class NewAtlas(FeedReader):
    key = "newatlas"
    slug = "newatlas"
    name = "New Atlas"
    brand = "New Atlas"
    tagline = "Science, tech and design that's new"
    accent = "#e1261c"
    origin = "https://newatlas.com"
    group = "Science"
    feeds = [("Latest", "https://newatlas.com/index.rss")]
    per_section = 30
    article_path = re.compile(r"/[a-z0-9-]+/[a-z0-9]+(?:-[a-z0-9]+)+/?")
    body_selector = "div.RichTextArticleBody-body"
    body_drop = ["[class*=Enhancement]", "[class*=newsletter]", "[class*=Newsletter]", "[class*=Promo]"]
    junk_text = re.compile(r"(?i)^(?:source:|sources?:)")
