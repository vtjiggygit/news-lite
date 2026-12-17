"""Bollywood and Indian film outlets (added 2026-12-03 at the user's request): front pages from their RSS feeds,
articles from their own pages, read with the feed-and-page reader (lite/sites/reader.py). Listed for everyone
(not behind the "More outlets" switch), in their own "Bollywood" group.

Looked at and left out: HerZindagi (no feed, only a mostly-lifestyle news sitemap), Filmfare (no feed),
India Today (its certificate doesn't verify from here)."""

import re

from lite.sites.loyaltylobby import FeedOnlySite
from lite.sites.reader import FeedReader


class Bollywood(FeedReader):
    group = "Bollywood"
    extra = False


class FilmiBeat(Bollywood):
    key = "filmibeat"
    slug = "filmibeat"
    name = "FilmiBeat"
    brand = "FilmiBeat"
    tagline = "Bollywood news, reviews and box office"
    accent = "#d6202f"
    origin = "https://www.filmibeat.com"
    feeds = [("Bollywood", "https://www.filmibeat.com/rss/feeds/bollywood-fb.xml"),
             ("Latest", "https://www.filmibeat.com/rss/feeds/filmibeat-fb.xml")]
    article_path = re.compile(r"/(?:[a-z0-9-]+/)+[a-z0-9-]+-\d+\.html")


class OneindiaEntertainment(Bollywood):
    key = "oneindia"
    slug = "oneindia"
    name = "Oneindia Entertainment"
    brand = "Oneindia"
    tagline = "Movies, reviews and celebrity news"
    accent = "#0b6b5a"
    origin = "https://www.oneindia.com"
    feeds = [("Entertainment", "https://www.oneindia.com/rss/news-entertainment-fb.xml")]
    article_path = re.compile(r"/entertainment/[a-z0-9-]+-\d+\.html")


class BollywoodHungama(Bollywood):
    key = "bollywoodhungama"
    slug = "bollywoodhungama"
    name = "Bollywood Hungama"
    brand = "Hungama"
    tagline = "Bollywood news and box office"
    accent = "#e4002b"
    origin = "https://www.bollywoodhungama.com"
    feeds = [("Latest", "https://www.bollywoodhungama.com/feed/")]
    article_path = re.compile(r"/news/(?:[a-z0-9-]+/)+")


class Koimoi(FeedOnlySite):
    """Its pages answer our requests with 403, but its feed carries each story in full (like Axios's)."""
    key = "koimoi"
    slug = "koimoi"
    name = "Koimoi"
    brand = "Koimoi"
    tagline = "Box office, reviews and Bollywood news"
    accent = "#f26522"
    origin = "https://www.koimoi.com"
    group = "Bollywood"
    feed_url = "https://www.koimoi.com/feed/"
    # Stories are /box-office/…, /reviews/…, /bollywood-news/…; /movie/<name>/ pages (and tag, author and
    # category lists) aren't, so links to them in a story open on Koimoi
    post_path = re.compile(r"/(?!(?:movies?|celebrit(?:y|ies)|tag|category|author|page)/)(?:[a-z0-9-]+/)+[a-z0-9-]+/?")
    body_drop = ["[class*=related]", "[class*=also-read]"]
    junk_text = re.compile(r"(?i)^(?:must read:|also read:|follow us:|for more such)|appeared first on koimoi")


class Pinkvilla(Bollywood):
    key = "pinkvilla"
    slug = "pinkvilla"
    name = "Pinkvilla"
    brand = "Pinkvilla"
    tagline = "Bollywood, box office and celebrity news"
    accent = "#e5007d"
    origin = "https://www.pinkvilla.com"
    feeds = [("Latest", "https://www.pinkvilla.com/rss.xml")]  # /feed went 404 on 2026-12-03
    article_path = re.compile(r"/entertainment/(?:[a-z0-9-]+/)*[a-z0-9-]+-\d+")


class VarietyIndia(Bollywood):
    key = "varietyindia"
    slug = "varietyindia"
    name = "Variety India"
    brand = "Variety India"
    tagline = "Film reviews and industry news"
    accent = "#111111"
    origin = "https://varietyindia.com"
    feeds = [("Latest", "https://varietyindia.com/feed/")]
    article_path = re.compile(r"/[a-z0-9-]+/?")
    body_selector = "div.inner-cont-details"
    body_drop = ["[class*=must-read]", "[class*=newsletter]", "[class*=alers]", "[class*=tag]"]
    junk_text = re.compile(r"(?i)^read more about")


class MathrubhumiMovies(Bollywood):
    key = "mathrubhumi"
    slug = "mathrubhumi"
    name = "Mathrubhumi English"
    brand = "Mathrubhumi"
    tagline = "Movies and music from Kerala and beyond"
    accent = "#0f4c81"
    origin = "https://english.mathrubhumi.com"
    feeds = [("Movies & music", "https://english.mathrubhumi.com/rss/movies-music")]
    article_path = re.compile(r"/movies-music/(?:[a-z0-9-]+/)*[a-z0-9-]+")


BOLLYWOOD = [FilmiBeat, BollywoodHungama, Koimoi, Pinkvilla, OneindiaEntertainment, VarietyIndia, MathrubhumiMovies]
