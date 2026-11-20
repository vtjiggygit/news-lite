"""News, sports and finance outlets added on 2026-11-19, behind the "More outlets" switch. Most are read with
the feed-and-page reader (lite/sites/reader.py); Gulf News runs on Quintype like Khaleej Times, and Lookout
Landing on Vox Media's platform like Field Gulls."""

import re
import urllib.parse

from lite.sites.gulf import KhaleejTimes
from lite.sites.reader import FeedReader, without_repeated_captions
from lite.sites.verge import FieldGulls

# ------------------------------------------------------------------------------------------------ News


class AbcNews(FeedReader):
    key = "abcnews"
    slug = "abcnews"
    name = "ABC News"
    brand = "ABC News"
    tagline = "U.S. and world news from ABC"
    accent = "#1d1d1b"
    origin = "https://abcnews.go.com"
    group = "News"
    extra_hosts = ("abcnews.com", "www.abcnews.com")
    feeds = [("Top stories", "https://abcnews.go.com/abcnews/topstories"),
             ("U.S.", "https://abcnews.go.com/abcnews/usheadlines"),
             ("World", "https://abcnews.go.com/abcnews/internationalheadlines")]
    STORY = re.compile(r"/(?!video/|Live)[A-Za-z]+(?:/[A-Za-z]+)?/[A-Za-z0-9-]+/story")
    WIRE = re.compile(r"/[A-Za-z]+/wireStory/[a-z0-9-]+-\d{6,}")  # wire copy (AP, Reuters): no query string

    def read_path(self, url):
        """ABC's own stories are /<Section>/<slug>/story?id=<n>: the id becomes the last part of our path."""
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(self.origin, url or ""))
        if parts.netloc not in self.hosts:
            return None
        if self.WIRE.fullmatch(parts.path):
            return parts.path
        story_id = urllib.parse.parse_qs(parts.query).get("id", [""])[0]
        if self.STORY.fullmatch(parts.path) and story_id.isdigit():
            return f"{parts.path}/{story_id}"
        return None

    def original(self, source_path):
        if self.WIRE.fullmatch(source_path):
            return self.origin + source_path
        path, _, story_id = source_path.rpartition("/")
        return f"{self.origin}{path}?id={story_id}"


class Cbc(FeedReader):
    key = "cbc"
    slug = "cbc"
    name = "CBC News"
    brand = "CBC"
    tagline = "Canadian and world news"
    accent = "#d40000"
    origin = "https://www.cbc.ca"
    group = "News"
    feeds = [("Top stories", "https://www.cbc.ca/webfeed/rss/rss-topstories"),
             ("World", "https://www.cbc.ca/webfeed/rss/rss-world"),
             ("Canada", "https://www.cbc.ca/webfeed/rss/rss-canada")]
    article_path = re.compile(r"/news/[a-z-]+(?:/[a-z-]+)?/[a-z0-9-]+-\d+\.\d+")
    body_selector = "div.story"
    body_drop = ["[class*=similarStories]", "[class*=relatedLinks]", "[class*=embeddedVideo]", ".adContainer"]


class Independent(FeedReader):
    key = "independent"
    slug = "independent"
    name = "The Independent"
    brand = "Independent"
    tagline = "UK and world news"
    accent = "#ec1a2e"
    origin = "https://www.independent.co.uk"
    group = "News"
    feeds = [("Latest", "https://www.independent.co.uk/news/rss"),
             ("World", "https://www.independent.co.uk/news/world/rss")]
    # Stories: /<section…>/<slug>-b<id>.html
    article_path = re.compile(r"/(?!topic/|author/|extras/)(?:[a-z0-9-]+/)+[a-z0-9-]+-b\d+\.html")
    body_selector = "#main"
    body_drop = ["[class*=newsletter]", "[class*=Newsletter]", "[data-component=related-links]", "[class*=inline-readmore]",
                 "[class*=Readmore]", "[class*=video]", "[class*=bookmark]", "[class*=modal]", "[id^=mos-]"]
    junk_text = re.compile(r"(?i)^(?:read more|join our commenting forum|thank you for registering|"
                           r"want to bookmark your favourite)")


class France24(FeedReader):
    key = "france24"
    slug = "france24"
    name = "France 24"
    brand = "France 24"
    tagline = "International news from Paris"
    accent = "#00a3e0"
    origin = "https://www.france24.com"
    group = "News"
    feeds = [("Latest", "https://www.france24.com/en/rss"),
             ("Europe", "https://www.france24.com/en/europe/rss")]
    # Stories: /en/<section>/<yyyymmdd>-<slug> (and the odd undated /en/<slug>); not TV shows, videos or live pages
    article_path = re.compile(r"/en/(?!tv-shows/|video/|live-news/|shows/)(?:[a-z0-9-]+/)*[a-z0-9-]+-[a-z0-9-]+")
    body_selector = "div.t-content__body"
    body_drop = ["[class*=m-em-quote]", "[class*=o-self-promo]", "[class*=m-interstitial]", "[class*=read-also]"]
    # A YouTube embed's consent notice and "Read more <headline>" links to other stories
    junk_text = re.compile(r"(?i)^(?:to display this content from|read more\b)")


class AbcAustralia(FeedReader):
    key = "abcau"
    slug = "abcau"
    name = "ABC News (Australia)"
    brand = "ABC Australia"
    tagline = "Australian and Asia-Pacific news"
    accent = "#00bfe8"
    origin = "https://www.abc.net.au"
    group = "News"
    feeds = [("Just in", "https://www.abc.net.au/news/feed/51120/rss.xml")]
    per_section = 30
    article_path = re.compile(r"/news/\d{4}-\d\d-\d\d/[a-z0-9-]+/\d+")


class Conversation(FeedReader):
    key = "conversation"
    slug = "conversation"
    name = "The Conversation"
    brand = "The Conversation"
    tagline = "Academics explain the news"
    accent = "#d8352a"
    origin = "https://theconversation.com"
    group = "News"
    feeds = [("Latest", "https://theconversation.com/us/articles.atom")]
    article_path = re.compile(r"/[a-z0-9]+(?:-[a-z0-9]+){2,}-\d{5,}")
    body_selector = "div[itemprop=articleBody]"
    body_drop = ["[class*=newsletter]", "[class*=republish]", "aside"]
    junk_text = re.compile(r"(?i)^(?:get our news|read more:|this article is republished)")


class Semafor(FeedReader):
    key = "semafor"
    slug = "semafor"
    name = "Semafor"
    brand = "Semafor"
    tagline = "Global news, with the reporter's view set apart"
    accent = "#dba73a"
    origin = "https://www.semafor.com"
    group = "News"
    feeds = [("Latest", "https://www.semafor.com/rss.xml")]
    per_section = 30
    article_path = re.compile(r"/article/\d\d/\d\d/\d{4}/[a-z0-9-]+")
    body_selector = "div.article-content"
    body_drop = ["[class*=newsletter]", "[class*=Newsletter]", "[class*=signup]", "[class*=SignUp]",
                 "span.suppress-rss", "[class*=navTitle]"]  # section-title icons and the in-story section menu


class FoxNews(FeedReader):
    key = "foxnews"
    slug = "foxnews"
    name = "Fox News"
    brand = "Fox News"
    tagline = "U.S. news, politics and opinion"
    accent = "#003366"
    origin = "https://www.foxnews.com"
    group = "News"
    feeds = [("Latest", "https://moxie.foxnews.com/google-publisher/latest.xml"),
             ("Politics", "https://moxie.foxnews.com/google-publisher/politics.xml"),
             ("World", "https://moxie.foxnews.com/google-publisher/world.xml")]
    article_path = re.compile(r"/(?!video|shows|category|person|media/video)[a-z-]+(?:/[a-z-]+)?/[a-z0-9]+(?:-[a-z0-9]+){2,}")
    body_selector = "div.article-body"
    body_drop = ["[class*=featured-video]", "[class*=related]", "[class*=ad-container]", "[class*=newsletter]",
                 "[class*=info]", "[class*=video-container]"]
    junk_text = re.compile(r"(?i)^(?:click here (?:to|for)|like what you.re reading|download the fox news app|"
                           r"get the fox news app|subscribe|fox news digital.s .* contributed)")


class IndianExpress(FeedReader):
    key = "indianexpress"
    slug = "indianexpress"
    name = "The Indian Express"
    brand = "Indian Express"
    tagline = "India's journalism of courage"
    accent = "#cf2e2e"
    origin = "https://indianexpress.com"
    group = "News"
    feeds = [("Latest", "https://indianexpress.com/feed/"),
             ("India", "https://indianexpress.com/section/india/feed/")]
    # Stories: /article/<section…>/<slug>-<id>/; live blogs are left out
    article_path = re.compile(r"/article/(?:[a-z0-9-]+/)+[a-z0-9-]+-\d{6,}/?")
    front_skip = re.compile(r"live-updates|live-blog|-live-")
    body_selector = "[id^=translation-content-body]"
    body_drop = ["[class*=ie-network-commenting]", "[class*=also-read]", "[class*=story-tags]", "[class*=embed]",
                 "[class*=subscriber]", "[class*=ie-first-publish]", ".ev-meter-content"]
    junk_text = re.compile(r"(?i)^(?:also read|click here to join|© the indian express)")


class HindustanTimes(FeedReader):
    key = "hindustantimes"
    slug = "hindustantimes"
    name = "Hindustan Times"
    brand = "Hindustan Times"
    tagline = "India and world news from Delhi"
    accent = "#0a74c0"
    origin = "https://www.hindustantimes.com"
    group = "News"
    feeds = [("Latest", "https://www.hindustantimes.com/feeds/rss/latest/rssfeed.xml"),
             ("India", "https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml")]
    article_path = re.compile(r"/(?!videos?/|photos?/|web-stories/)(?:[a-z0-9-]+/)+[a-z0-9-]+-\d{15}\.html")
    front_skip = re.compile(r"live-updates|-live-")
    harmless_class = re.compile(r"^taboola-readmore$")  # the story's wrapper
    body_selector = "div.artContent"
    body_drop = ["[class*=storyAd]", "[class*=moreFrom]", "[class*=relatedStory]", "[class*=embed]", "[class*=freeReadAd]"]
    junk_text = re.compile(r"(?i)^(?:catch your daily dose|stay updated with|get latest news|"
                           r"for more updates|also read)")


class Scroll(FeedReader):
    key = "scroll"
    slug = "scroll"
    name = "Scroll.in"
    brand = "Scroll"
    tagline = "Indian news, politics and culture"
    accent = "#e5001e"
    origin = "https://scroll.in"
    group = "News"
    feeds = [("Latest", "https://feeds.feedburner.com/ScrollinArticles.rss")]
    article_path = re.compile(r"/(?:article|latest|reel|magazine)/\d+/[a-z0-9-]+")
    body_selector = "#article-contents"
    body_drop = ["[class*=related]", "[class*=support-scroll]", "[class*=subscribe]", "[class*=membership]"]
    junk_text = re.compile(r"(?i)^(?:we welcome your comments at|support scroll|we've been reporting)")


class GulfNews(KhaleejTimes):
    """Gulf News runs on Quintype, like Khaleej Times: section feeds for the front page, the story API for articles."""
    extra = True
    key = "gulfnews"
    slug = "gulfnews"
    name = "Gulf News"
    brand = "Gulf News"
    tagline = "UAE and Gulf news from Dubai"
    accent = "#cc0000"
    origin = "https://gulfnews.com"
    group = "News"
    feeds = [("UAE", "https://gulfnews.com/api/v1/collections/uae.rss"),
             ("World", "https://gulfnews.com/api/v1/collections/world.rss"),
             ("Business", "https://gulfnews.com/api/v1/collections/business.rss"),
             ("Sport", "https://gulfnews.com/api/v1/collections/sport.rss")]
    # Stories: /<section…>/<slug>-1.<id>
    article_path = re.compile(r"/(?!videos?/|api/|author/|topics?/|tags?/|photos?/)(?:[a-z0-9-]+/)+[a-z0-9-]+-\d\.\d{6,}")
    IMAGES = "https://media.assettype.com/"

    @property
    def hosts(self):
        return {"gulfnews.com", "www.gulfnews.com"}

    def article(self, path):
        a = super().article(path)
        return dict(a, body=without_repeated_captions(a["body"]))

    @classmethod
    def picture(cls, key, width=900):
        return f"{cls.IMAGES}{urllib.parse.quote(key)}?w={width}" if key else ""

    def front(self):
        front = super().front()
        for _, stories in front["sections"]:
            stories[:] = stories[:20]
            for st in stories:  # the feeds' pictures come in full size
                if st["image"].startswith(self.IMAGES):
                    base = st["image"].split("?")[0]
                    st["image"], st["lead_image"] = base + "?w=400", base + "?w=900"
        return front


class TheNational(FeedReader):
    key = "thenational"
    slug = "thenational"
    name = "The National"
    brand = "The National"
    tagline = "UAE and Middle East news from Abu Dhabi"
    accent = "#1e3c78"
    origin = "https://www.thenationalnews.com"
    group = "News"
    feeds = [("Latest", "https://www.thenationalnews.com/arc/outboundfeeds/rss/?outputType=xml")]
    per_section = 30
    # Stories: /<section…>/<yyyy>/<mm>/<dd>/<slug>/; not podcasts or videos
    article_path = re.compile(r"/(?!podcasts/|videos?/|opinion/cartoon/)(?:[a-z0-9-]+/)+\d{4}/\d\d/\d\d/[a-z0-9-]+/?")
    body_drop = ["[class*=newsletter]", "[class*=Newsletter]", "[class*=related]", "[class*=Related]",
                 "[class*=ad-]", "[class*=promo]", "[class*=KeyWidget]", "[class*=ActionText]"]  # "Read More" boxes


# ------------------------------------------------------------------------------------------------ Sports


class CbsSports(FeedReader):
    key = "cbssports"
    slug = "cbssports"
    name = "CBS Sports"
    brand = "CBS Sports"
    tagline = "NFL, NBA, MLB and college sports"
    accent = "#0b3b8c"
    origin = "https://www.cbssports.com"
    group = "Sports"
    feeds = [("Headlines", "https://www.cbssports.com/rss/headlines/")]
    article_path = re.compile(r"/[a-z0-9-]+(?:/[a-z0-9-]+)?/news/[a-z0-9-]+/?")
    # Betting picks and sportsbook promotions
    front_skip = re.compile(r"/(?:betting|prediction|fantasy)/|-odds|-picks|promo-code|-prediction")
    body_selector = "div.Article-bodyContent"
    body_drop = ["[class*=Article-subHead]", "[class*=OddsWidget]", "[class*=BettingWidget]", "[class*=related]",
                 "[class*=newsletter]", "[class*=PromoBlock]"]
    junk_text = re.compile(r"(?i)^(?:want more|sign up for|join sportsline|see .* picks at sportsline)")


class YahooSports(FeedReader):
    key = "yahoosports"
    slug = "yahoosports"
    name = "Yahoo Sports"
    brand = "Yahoo Sports"
    tagline = "Sports news, scores and analysis"
    accent = "#6001d2"
    origin = "https://sports.yahoo.com"
    group = "Sports"
    feeds = [("Latest", "https://sports.yahoo.com/rss/")]
    article_path = re.compile(r"/(?:[a-z0-9-]+/)*(?:articles?|news)/[a-z0-9-]+-\d{6,}\.html")
    front_skip = re.compile(r"-odds-|betting|best-bets")
    body_drop = ["[class*=sda]", "[class*=sdaContainer]", "[class*=caas-readmore]", "[class*=link-box]", "[class*=bet]",
                 "img[alt*=subscribe i]"]  # partners' "Click Above to Subscribe" banners
    # ...and their sign-off promos ("— Enjoy free coverage ... with The Big Lead Newsletter —")
    junk_text = re.compile(r"(?i)^(?:story continues|read more|this article originally appeared)|"
                           r"enjoy free coverage of the top news|^click above to subscribe")


class SportingNews(FeedReader):
    key = "sportingnews"
    slug = "sportingnews"
    name = "The Sporting News"
    brand = "Sporting News"
    tagline = "NFL, NBA, MLB and global sports"
    accent = "#1e2a3a"
    origin = "https://www.sportingnews.com"
    group = "Sports"
    feeds = [("Latest", "https://www.sportingnews.com/us/rss")]
    article_path = re.compile(r"/us/(?:[a-z0-9-]+/)+news/[a-z0-9-]+/[0-9a-z]{16,}")
    front_skip = re.compile(r"betting|-odds|-picks|promo-code|bonus-code")
    body_drop = ["[class*=related]", "[class*=newsletter]", "[class*=betting]", "[class*=watch-]", "[class*=author]",
                 "[class*=breadcrumb]", "[class*=share]"]
    junk_text = re.compile(r"(?i)^(?:watch .* with (?:fubo|sling)|stream .* on|more:|related:)")


class LookoutLanding(FieldGulls):
    """Lookout Landing, SB Nation's Seattle Mariners site: Vox Media's platform, read like Field Gulls."""
    extra = True
    key = "lookoutlanding"
    slug = "lookoutlanding"
    name = "Lookout Landing"
    brand = "Lookout Landing"
    tagline = "Seattle Mariners news and analysis"
    accent = "#005c5c"
    origin = "https://www.lookoutlanding.com"
    group = "Sports"


# ------------------------------------------------------------------------------------------------ Finance


class FoxBusiness(FoxNews):
    key = "foxbusiness"
    slug = "foxbusiness"
    name = "Fox Business"
    brand = "Fox Business"
    tagline = "Markets, money and business news"
    accent = "#a41e22"
    origin = "https://www.foxbusiness.com"
    group = "Finance"
    feeds = [("Latest", "https://moxie.foxbusiness.com/google-publisher/latest.xml"),
             ("Markets", "https://moxie.foxbusiness.com/google-publisher/markets.xml")]


class Livemint(FeedReader):
    key = "livemint"
    slug = "livemint"
    name = "Mint"
    brand = "Mint"
    tagline = "Indian business, markets and money"
    accent = "#f26522"
    origin = "https://www.livemint.com"
    group = "Finance"
    feeds = [("News", "https://www.livemint.com/rss/news"), ("Markets", "https://www.livemint.com/rss/markets"),
             ("Money", "https://www.livemint.com/rss/money")]
    article_path = re.compile(r"/(?!videos?/|podcasts?/)(?:[a-z0-9-]+/)+[a-z0-9-]+-\d{14}\.html")
    front_skip = re.compile(r"live-updates|-live-blog|liveblog")
    body_selector = "div.storyContent"
    body_drop = ["[class*=alsoRead]", "[class*=moreAbout]", "[class*=relatedStories]", "[class*=paywall]",
                 "[class*=storyAd]", "[class*=Ad_]", "[class*=embed]"]
    junk_text = re.compile(r"(?i)^(?:catch all the|download the mint|also read|key takeaways$|"
                           r"disclaimer: the views and recommendations)")


class BusinessStandard(FeedReader):
    key = "businessstandard"
    slug = "businessstandard"
    name = "Business Standard"
    brand = "Business Standard"
    tagline = "Indian business and markets news"
    accent = "#a71e22"
    origin = "https://www.business-standard.com"
    group = "Finance"
    feeds = [("Latest", "https://www.business-standard.com/rss/latest.rss"),
             ("Markets", "https://www.business-standard.com/rss/markets-106.rss")]
    article_path = re.compile(r"/(?!video-gallery/|podcasts?/)(?:[a-z0-9-]+/)+[a-z0-9-]+-\d{9,}_1\.html")
    front_skip = re.compile(r"-live-|live-updates|liveblog")
    body_drop = ["[class*=readmore]", "[class*=ReadMore]", "[class*=relatedNews]", "[class*=MoreFrom]",
                 "[class*=subscribe]", "[class*=Subscribe]", "[class*=storyAd]"]
    junk_text = re.compile(r"(?i)^(?:first published:|also read|disclaimer:|(?:to )?subscribe to business standard)")
