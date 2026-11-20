"""Outlets added on 2026-11-19, behind the "More outlets" switch, that are WordPress sites (read through their
REST API, lite/sites/wordpress.py) or blogs read with the feed-and-page reader (lite/sites/reader.py): ProPublica,
ZDNet, ScienceAlert, Popular Science, NASA, the points-and-travel blogs, the Seattle neighborhood sites and Wolf
Street."""

import re

from bs4 import BeautifulSoup

from lite.sites.reader import DEALS, FeedReader, without_title_heading
from lite.sites.wordpress import WordPress


class MoreWordPress(WordPress):
    extra = True  # one of the outlets behind the "More outlets" switch
    front_embed = "wp:featuredmedia,wp:term"  # without authors: several of these APIs take 10 s with them

    def article(self, path):
        a = super().article(path)
        return dict(a, body=without_title_heading(a["body"], a["title"]))


# ------------------------------------------------------------------------------------------------ News, tech, science


class ProPublica(MoreWordPress):
    key = "propublica"
    slug = "propublica"
    name = "ProPublica"
    brand = "ProPublica"
    tagline = "Investigative journalism in the public interest"
    accent = "#2f6ea0"
    origin = "https://www.propublica.org"
    group = "News"
    front_count = 20
    front_embed = "wp:featuredmedia"  # its posts are long; authors and terms would slow the API down
    body_drop = ["[class*=newsletter]", "[class*=donate]", "[class*=promo]", "[class*=related]", "[class*=bb-ad]",
                 "[class*=series]", "[class*=article-footer]"]
    junk_text = re.compile(r"(?i)^(?:do you have information|we.re trying something new|"
                           r"propublica is a nonprofit newsroom|read more$|sign up for)")


class ZdNet(MoreWordPress):
    key = "zdnet"
    slug = "zdnet"
    name = "ZDNET"
    brand = "ZDNET"
    tagline = "Tech news, how-tos and reviews"
    accent = "#d32f2f"
    origin = "https://www.zdnet.com"
    group = "Tech"
    front_skip = DEALS
    body_drop = ["[class*=product]", "[class*=affiliate]", "[class*=newsletter]", "[class*=pinbox]", "[class*=c-shortcode]",
                 "[class*=related]"]
    junk_text = re.compile(r"(?i)^(?:also:|zdnet'?s key takeaways$|get the morning'?s top stories|"
                           r"follow zdnet:|zdnet recommends$)")


class ScienceAlert(MoreWordPress):
    key = "sciencealert"
    slug = "sciencealert"
    name = "ScienceAlert"
    brand = "ScienceAlert"
    tagline = "Science news, from space to the human body"
    accent = "#e1261c"
    origin = "https://www.sciencealert.com"
    group = "Science"
    junk_text = re.compile(r"(?i)^(?:the research has been published in|related:)")


class PopularScience(MoreWordPress):
    key = "popsci"
    slug = "popsci"
    name = "Popular Science"
    brand = "Popular Science"
    tagline = "Science, environment and technology"
    accent = "#e4002b"
    origin = "https://www.popsci.com"
    group = "Science"
    front_count = 40
    # Sponsored posts and the /gear/ shopping and deal posts stay off the front page
    front_skip = re.compile(DEALS.pattern + r"|/sponsored-content/|/gear/", re.I)
    body_drop = ["[class*=product]", "[class*=affiliate]", "[class*=newsletter]", "[class*=related]"]
    junk_text = re.compile(r"(?i)^(?:we may earn revenue from the products|get the popular science newsletter)")


class Nasa(MoreWordPress):
    key = "nasa"
    slug = "nasa"
    name = "NASA"
    brand = "NASA"
    tagline = "News from NASA's missions and science"
    accent = "#0b3d91"
    origin = "https://www.nasa.gov"
    group = "Science"
    not_posts = frozenset({"centers-and-facilities", "organizations", "people", "podcasts-and-audio", "nasa-plus"})
    body_drop = ["[class*=hds-credits]", "[class*=hds-share]", "[class*=hds-related]", "[class*=hds-meta]",
                 "[class*=hds-topic-cards]"]


# ------------------------------------------------------------------------------------------------ Points & travel


class UpgradedPoints(FeedReader):
    key = "upgradedpoints"
    slug = "upgradedpoints"
    name = "Upgraded Points"
    brand = "Upgraded Points"
    tagline = "Points, miles and travel news"
    accent = "#1f5ba8"
    origin = "https://upgradedpoints.com"
    group = "Points & travel"
    feeds = [("Latest", "https://upgradedpoints.com/feed/")]
    article_path = re.compile(r"/(?!author/|category/|tag/|go/)(?:[a-z0-9-]+/)*[a-z0-9]+(?:-[a-z0-9]+){2,}/?")
    body_selector = "div.articleContent"
    body_drop = ["[class*=cardTable]", "section[id^=card_table]", "[class*=cardHighlights]", "[class*=card-box]", "[class*=CardBox]", "[class*=offer]", "[class*=disclosure]", "[class*=Disclosure]",
                 "[class*=author]", "[class*=newsletter]", "[class*=toc]", "[class*=Toc]", "[class*=apply]"]
    junk_text = re.compile(r"(?i)^(?:editorial disclaimer|the information regarding .* was independently collected|"
                           r"we may be compensated|upgraded points (?:news )?(?:is|has partnered))")


class LiveAndLetsFly(MoreWordPress):
    key = "lalf"
    slug = "lalf"
    name = "Live and Let's Fly"
    brand = "Live and Let's Fly"
    tagline = "Airline news, reviews and opinion"
    accent = "#0d3b66"
    origin = "https://liveandletsfly.com"
    group = "Points & travel"
    body_drop = ["[class*=card-offer]", "[class*=apply]", "[class*=newsletter]", "[class*=sharedaddy]"]


class HeadForPoints(FeedReader):
    key = "headforpoints"
    slug = "headforpoints"
    name = "Head for Points"
    brand = "Head for Points"
    tagline = "Avios, airline and hotel deals from the UK"
    accent = "#0b6e4f"
    origin = "https://www.headforpoints.com"
    group = "Points & travel"
    feeds = [("Latest", "https://www.headforpoints.com/feed/")]
    article_path = re.compile(r"/\d{4}/\d\d/\d\d/[a-z0-9-]+/?")
    front_skip = re.compile(r"click-here-for-the-forum|-chat-and-new-deals")  # the daily forum and chat threads
    body_selector = "div.article-content__main"
    body_drop = ["[class*=newsletter]", "[class*=hfp-ad]", "[class*=related]", "[class*=share]", "[class*=author]",
                 "[class*=comment]", "[class*=bonus-box]"]
    junk_text = re.compile(r"(?i)^(?:want to earn more points|like this article\? never miss|"
                           r"get the free head for points|\(?\s*head for points is the uk.s biggest)|"
                           r"sign up to our free weekly newsletter")


class Pyok(MoreWordPress):
    key = "pyok"
    slug = "pyok"
    name = "Paddle Your Own Kanoo"
    brand = "PYOK"
    tagline = "Airline and cabin crew news"
    accent = "#1d5d90"
    origin = "https://paddleyourownkanoo.com"
    group = "Points & travel"
    body_drop = ["[class*=newsletter]", "[class*=sharedaddy]", "[class*=related]"]


class PrinceOfTravel(FeedReader):
    key = "princeoftravel"
    slug = "princeoftravel"
    name = "Prince of Travel"
    brand = "Prince of Travel"
    tagline = "Points and miles from Canada"
    accent = "#2a2a6a"
    origin = "https://princeoftravel.com"
    group = "Points & travel"
    feeds = [("Latest", "https://princeoftravel.com/feed/")]
    article_path = re.compile(r"/(?:news|deals|reviews|guides|blog|credit-cards|travel)/[a-z0-9-]+/?")
    body_drop = ["div.not-prose", "[class*=card-]", "[class*=newsletter]", "[class*=author]", "[class*=share]", "[class*=toc]",
                 "[class*=related]", "[class*=comments]", "[class*=apply]", "[class*=disclosure]"]
    junk_text = re.compile(r"(?i)^(?:conclusion$|apply now|learn more$)")


class AwardWallet(FeedReader):
    key = "awardwallet"
    slug = "awardwallet"
    name = "AwardWallet"
    brand = "AwardWallet"
    tagline = "Loyalty program news and guides"
    accent = "#4684ee"
    origin = "https://awardwallet.com"
    group = "Points & travel"
    feeds = [("Latest", "https://awardwallet.com/blog/feed/")]
    article_path = re.compile(r"/(?!feed|go/|credit-cards/apply)(?:blog|news|airlines|hotels|credit-cards|"
                              r"travel|[a-z-]+)/(?:[a-z0-9-]+/)*[a-z0-9]+(?:-[a-z0-9]+){1,}/?")
    body_drop = ["[class*=qs-]", "[class*=card-review]", "[class*=CardReview]", "[class*=offer]", "[class*=apply]", "[class*=author]",
                 "[class*=disclosure]", "[class*=toc]", "[class*=share]", "[class*=newsletter]", "[class*=related]",
                 "[class*=comments]"]
    junk_text = re.compile(r"(?i)^(?:editorial note:|advertiser disclosure|the comments below are not provided)")


# ------------------------------------------------------------------------------------------------ Seattle


class TheStranger(MoreWordPress):
    key = "stranger"
    slug = "stranger"
    name = "The Stranger"
    brand = "The Stranger"
    tagline = "Seattle news, politics and arts"
    accent = "#e1001a"
    origin = "https://www.thestranger.com"
    group = "Seattle"
    junk_text = re.compile(r"(?i)^(?:support the stranger|the stranger is supported by readers)")


class PubliCola(MoreWordPress):
    key = "publicola"
    slug = "publicola"
    name = "PubliCola"
    brand = "PubliCola"
    tagline = "Seattle city politics and policy"
    accent = "#b5121b"
    origin = "https://publicola.com"
    group = "Seattle"
    junk_text = re.compile(r"(?i)^(?:publicola is supported by|if you value|thank you for reading)")


class WestSeattleBlog(FeedReader):
    key = "wsb"
    slug = "wsb"
    name = "West Seattle Blog"
    brand = "West Seattle Blog"
    tagline = "West Seattle news, around the clock"
    accent = "#1a6aa5"
    origin = "https://westseattleblog.com"
    group = "Seattle"
    feeds = [("Latest", "https://westseattleblog.com/feed/")]
    article_path = re.compile(r"/\d{4}/\d\d/[a-z0-9-]+/?")
    body_selector = "div.entry, div.post-content, div.entry-content"
    body_drop = ["#comments", "[class*=comment]", "[class*=sharedaddy]", "[class*=jp-relatedposts]", ".postmetadata"]
    min_words = 30  # breaking-news posts are often a few lines


class KirklandReporter(MoreWordPress):
    key = "kirkland"
    slug = "kirkland"
    name = "Kirkland Reporter"
    brand = "Kirkland Reporter"
    tagline = "Kirkland and Eastside news"
    accent = "#1c4e80"
    origin = "https://www.kirklandreporter.com"
    group = "Seattle"
    body_drop = ["[class*=newsletter]", "[class*=related]", "[class*=ad-]"]
    junk_text = re.compile(r"(?i)^(?:talk to us|sign up for our|read more local news)")


class CapitolHillSeattle(MoreWordPress):
    key = "chs"
    slug = "chs"
    name = "Capitol Hill Seattle Blog"
    brand = "CHS"
    tagline = "Capitol Hill news, since 2006"
    accent = "#5c2d91"
    origin = "https://www.capitolhillseattle.com"
    group = "Seattle"
    body_drop = ["[class*=sharedaddy]", "[class*=jp-relatedposts]", "[class*=subscribe]"]
    junk_text = re.compile(r"(?i)paywall-free|subscribe to chs|^(?:subscribe and support chs|chs is supported by)|"
                           r"pay what you can community news site")

    def prepare_content(self, content):
        """Without the Patreon pitch at the end of every post (a box of its own, not a paragraph)."""
        soup = BeautifulSoup(content, "html.parser")
        for a in soup.select("a[href*='patreon.com']"):
            box = a.find_parent("div")
            if box is not None and not box.decomposed:
                box.decompose()
        return str(soup)


# ------------------------------------------------------------------------------------------------ Finance


class WolfStreet(MoreWordPress):
    key = "wolfstreet"
    slug = "wolfstreet"
    name = "Wolf Street"
    brand = "Wolf Street"
    tagline = "Economy, markets and housing, with charts"
    accent = "#1f4e79"
    origin = "https://wolfstreet.com"
    group = "Finance"
    front_count = 20
    junk_text = re.compile(r"(?i)^(?:enjoy reading wolf street and want to support it|"
                           r"would you like to be notified via email when wolf street)")
