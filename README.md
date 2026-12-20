# News Lite

One ad-free, clutter-free mobile news site for several outlets, live at **https://news.vtjiggy.duckdns.org**.
The ☰ menu lists the outlets by group; each one lives under its own path:

| Outlet | Path | Read from | Recommendations shown under articles |
|---|---|---|---|
| **News** | | | |
| Times of India | `/toi/` | the JSON its pages embed (`window.App`) + a TOI body parser | "More from…" / "Featured In…"; has search |
| The Guardian | `/guardian/` | `<url>.json?dcr=true` + its onward-content API | "More on this story" / "Related stories" |
| BBC News | `/bbc/` | Next.js data + the article's `data-component` blocks | the links box, "More from BBC News" |
| NDTV | `/ndtv/` | server-rendered pages (several templates) | "Related Stories" |
| Al Jazeera | `/aljazeera/` | homepage + its RSS feed; article pages | none (loaded by JavaScript) |
| Axios | `/axios/` | its open full-text RSS feed (pages are behind Cloudflare): the ~100 newest stories | none |
| **Tech** | | | |
| CNET | `/cnet/` | server-rendered WordPress pages | "Related Stories" |
| XDA Developers, Android Police | `/xda/`, `/androidpolice/` | Valnet pages (`#article-body`) | "Recommended" |
| 9to5Google | `/9to5google/` | WordPress REST API | none |
| Ars Technica | `/ars/` | server-rendered pages (its API refuses outside requests) | none |
| The Verge | `/verge/` | Next.js data (front) + article pages | "Related", "More in <section>" |
| Engadget | `/engadget/` | homepage cards (dates from its RSS) + article pages | none |
| Slashdot | `/slashdot/` | front page and story pages, fetched as a desktop browser (phones get a bot challenge); a story is its summary + source link, no comments | none |
| Tom's Hardware | `/tomshardware/` | server-rendered pages; Premium (members-only) stories open on the original | none |
| PCMag | `/pcmag/` | server-rendered pages; "best" picks and deals kept off the front | "Recommended by Our Editors" |
| PCWorld | `/pcworld/` | WordPress REST API (posts at /article/<id>/<slug>.html) | none |
| GSMArena | `/gsmarena/` | m.gsmarena.com pages; multi-page reviews | "Related", "Recommended" |
| **Points & travel** | | | |
| The Points Guy | `/tpg/` | Next.js data; Mobiledoc bodies | related stories / recommended tiles |
| One Mile at a Time | `/omaat/` | WordPress REST API | none |
| Frequent Miler | `/frequentmiler/` | WordPress REST API + article page | the page's related-posts block |
| View from the Wing | `/vftw/` | WordPress REST API | Jetpack related posts |
| BoardingArea | `/boardingarea/` | WordPress REST API | none |
| LoyaltyLobby | `/loyaltylobby/` | its RSS feed (full text of the ~14 newest posts) | none |
| **Finance** | | | |
| Yahoo Finance | `/yahoofinance/` | latest-news page + article pages; partner teasers link out | none (loaded by JavaScript) |
| Stocktwits | `/stocktwits/` | the Next.js data its pages embed | its related articles |
| The Motley Fool | `/fool/` | Investing News page + article pages | none |
| CNBC | `/cnbc/` | its RSS feeds (top news, tech, investing, world) + article pages; CNBC Pro stories open on cnbc.com | none |
| TheStreet | `/thestreet/` | its open full-text RSS feed (pages are behind DataDome): the 50 newest stories | none |
| Trefis | `/trefis/` | /articles + article pages (without the portfolio pitch) | none |
| 24/7 Wall St. | `/247wallst/` | WordPress REST API | none |
| **Seattle** | | | |
| The Seattle Times | `/seattletimes/` | its RSS feeds (front); full stories with the owner's subscriber login (`seattletimes_cookie` in settings.local.json), else headline + summary + link | "Most Read" |
| KOMO News | `/komo/` | server-rendered pages | "Trending" |
| KIRO 7 | `/kiro7/` | Arc Publishing JSON (`Fusion.globalContent`) | "Trending" |
| FOX 13 Seattle | `/fox13/` | server-rendered pages | "More from FOX 13", "Trending" |

**Home page (MSN layout)**: an msn.com-style grid of cards (`lite/msn.py`). Since 2026-12-11 it is the only
home page: the MSN and Feed switches, the news-feed page and the outlet list were removed (every outlet is in
the ☰ menu), and the old `/msn` and `/feed` links just go home.

**Weather on top** (feature flag, 2026-12-11; `lite/weather.py`): Seattle's weather at the top of the home and
section pages. By default a one-line bar: now (feels-like, high/low, rain chance) with the next 24 hours as small
pills beside it (under it on a phone). The ⌄ button opens the full panel: sunrise/sunset on a sun arc, wind with a
compass arrow, the next 24 hours (with sunrise/sunset in place) and 10 days (high/low bars, rain chance, peak
wind); Hourly / 10-day tabs on phones, both on wide screens. Open or not is remembered per device (localStorage
wxOpen). With it on, the weather card in the grid goes away. Per-device switch "Weather on top" under Beta in the
☰ menu (`/weather?on=1|0`, cookie `lite_weather_top`); it is on by default for everyone since
2026-12-11 (`"weather_top_default"` in settings.local.json, true; false turns it off by default). Check: `python scratch/weather_ui.py [base]`.

**Live scores** (`lite/scores.py`): two cards on the MSN page, from ESPN's public JSON feeds.
- **NFL**: this week's games from the NFL scoreboard: on now, then coming up, then finished. The Seahawks come
  first among games on the same day.
- **India cricket**: India's men's Tests, ODIs and T20Is from ESPN's cricket header feed. ESPN only keeps a day
  or two there, so matches are remembered in `scores_state.json` (gitignored). Every 3 hours the series'
  own scoreboard is read for the next match and the last result.
- Scores are fetched in the background: every 30 s (cricket 60 s) while play is on and someone looked in the
  last 10 minutes, else every 10 minutes. The page asks `/scores` for fresh cards every 30 s while play is on.
- A card with play going on moves up to just after the picture carousel.

**More outlets (beta, behind a switch)**: 50 more outlets added on 2026-11-19 (`MORE` in
`lite/sites/__init__.py`), listed only on devices that turn on **More outlets** under Beta in the ☰ menu
(`/more?on=1|0`, remembered in the `lite_more` cookie). Each joins the end of its group and is marked NEW in the
outlet list. With the switch off, nothing lists them (landing page, feed, MSN, menu, search, random, /go/,
"Also covering"), and their front pages redirect home. They still load in the background with the feed, so
switching on is instant. To list them for everyone, set `"more_outlets_default": true` in settings.local.json and
restart; a device can still switch them off.

- News: ABC News, CBC, The Independent, France 24, ABC Australia, The Conversation, ProPublica, Semafor, Fox
  News, The Indian Express, Hindustan Times, Scroll.in, Gulf News, The National
- Tech: Wired, Mashable, ZDNET, Gizmodo, Android Authority, Android Central, MacRumors, AppleInsider, Windows
  Central, BleepingComputer, TechRadar
- Science: ScienceDaily, Popular Science, ScienceAlert, NASA, Smithsonian, New Atlas
- Points & travel: Upgraded Points, Live and Let's Fly, Head for Points, Paddle Your Own Kanoo, Prince of
  Travel, AwardWallet
- Seattle: The Stranger, PubliCola, West Seattle Blog, Kirkland Reporter, Capitol Hill Seattle Blog
- Sports: CBS Sports, Yahoo Sports, The Sporting News, Lookout Landing
- Finance: Fox Business, Mint, Business Standard, Wolf Street

Most are read with `lite/sites/reader.py` (front page from RSS feeds, articles from their pages); the others
reuse the WordPress, Future plc (TechRadar, Android Central, Windows Central), Quintype (Gulf News) and Vox
Media (Lookout Landing) readers. Stories a page marks as not free to read open on the outlet's site and drop
off its front page. Considered and left out: Politico, Sky News, Times of Israel, Neowin, Benzinga, Arab News
(they block automated requests); Vox, The Hindu, The Week, Economic Times, Scientific American, Skift, Fortune,
CS Monitor (paywalled); CNN, USA Today, DW (feeds stale or broken); Time, Newsweek, ThePrint, Wccftech, The
Urbanist (their certificate chains fail to verify from here); MarketWatch and Barron's (DataDome, like WSJ);
Phys.org (rate-limited this address with 429s and 403s after a day of testing; its reader is kept, unlisted).

Articles have a **Next ›** button and an **Up next** card that follow the outlet's front-page order.

**Search** (the magnifier next to "News Lite") looks through the latest stories of every outlet, plus the
outlets' own searches where they have one (TOI and the WordPress blogs; those outlets also get a search
of their own). A match needs every word in the headline, summary or section (the outlets' own searches also
look inside articles). Results are newest first; undated stories from front pages count as current.
"Next" replaces the history entry, so Back always returns to the list, which scrolls to the last story read.

**Finding an outlet**: every outlet is listed by group in the ☰ menu. On an outlet's pages, the house button in
the top bar goes back to the home page.

**The newsstand** (each outlet's latest stories, up to 8) feeds the home page, the ☰ menu and /latest. Articles
opened from the home page carry `?from=feed`: Next follows the home page, and Back returns to the same spot.
(Until 2026-12-11 it was also a page of its own, a row per outlet, behind the Feed switch.)

The newsstand is built when the server starts and rebuilt in the background every 4 minutes while someone has
used it in the last 12 hours, so opening it never waits on the outlets. If the last build is older than
15 minutes (the server sat idle), the visit waits at most 4 seconds and leaves slower outlets for the next
build.

**Home page extras** (lite/extras.py, refreshed in the background with each newsstand build):
a Today line (date, Seattle weather from Open-Meteo, the S&P 500 / Dow / Nasdaq from Yahoo, linking to Classic
Finance); **Trending searches** from Google Trends' daily RSS (Washington, then
the US), each with how many News Lite stories match. Each chip is a search of every outlet, which also lists
Google's news links for the term ("Around the web", opened through /go/).

**Article extras**: reading time, and **Also covering this story**: the same story at other outlets, matched
by shared headline words against the outlets' current front pages.

**Opening any link: `/go/<article URL>`** (used by Classic Finance's news). It redirects to the reader page
of the outlet that handles the article (`/go/https://finance.yahoo.com/...` → `/yahoofinance/read/...`),
dropping tracking parameters. A page on an outlet's site that its reader doesn't show opens the original.
Sites without an outlet go to the general reader (`/web/read/<host>/<path>`, unlisted): the page's
schema.org data plus its main block of paragraphs. It shows nothing marked as not free to read, and it only
fetches public addresses (redirects included).
MSN's pages are empty until their script runs, so its articles and slideshows are read from the JSON that script
fetches (assets.msn.com); MSN videos get a note and a link.

Not included:
- AP News: apnews.com answers every automated request with a Cloudflare bot challenge.
- Thrifty Traveler (since 2026-10-12): bot challenge on its pages, API and feed switched off. Its links open
  on its own site.
- LoyaltyLobby's pages have the same challenge, but it serves its RSS feed openly. So only posts
  still in that feed can be read here; older links go to the original.
- BBC sport pages, NDTV videos, live blogs and sports.ndtv.com link to the original.

Left out everywhere:
- Ads, trackers, share and comment widgets, polls, video embeds and galleries.
- Newsletter, app and AI-assistant promos.
- Credit-card offer widgets and affiliate/"shop" links and asides.
- Sponsored and partner posts, and paywalled TOI+ stories.
- Affiliate product pages: CNET "best X" roundups and deals, OMAAT/TPG credit-card reviews, and the
  Guardian's The Filter.
- Deal posts are readable but kept off front pages.

## How it works

- `lite/core.py`:
  - fetching (each outlet may make at most 60 requests/minute to its source) and caching;
  - the HTML cleaner and `link_stories`, which reads story lists from plain HTML;
  - the page layout and the newsstand;
  - the PIN lock and the HTTP server.
- `lite/sites/*.py`: the outlets. Shared bases are `wordpress.py` (WordPress REST API), `valnet.py`
  (XDA, Android Police) and `seattle.py` (the three stations). The other outlets have one module each, except
  the 50 behind the More outlets switch: `more_news.py`, `more_tech.py` and `more_blogs.py`, most on the
  feed-and-page reader in `reader.py`.

## Run locally

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python server.py
```

`NEWS_LITE_HOST` (default 127.0.0.1) and `NEWS_LITE_PORT` (default 5101) set where it listens.

## PIN

Every page asks for a PIN until the device has entered it once; a signed, HttpOnly (and, behind HTTPS,
Secure) cookie then remembers the device for 400 days — one PIN entry covers all outlets. The PIN lives
in `settings.local.json` (not in git): `{"pin": "...", "cookie_key": "<generated>"}`; it may also
hold `seattletimes_cookie`, the subscriber login used only for Seattle Times requests. Changing it signs
every device out. Five wrong tries from one address lock it out for 15 minutes.

## Installing as an app

Chrome can install News Lite (⋮ › Add to Home screen › Install): it opens in its own window, and a story
that opens on its outlet's site (WSJ) shows over it with an ✕ back to News Lite. The manifest
(`/manifest.webmanifest`) and the icons in `lite/static/` (drawn by `tools/make_icons.py`) are served
without the PIN, because Chrome fetches them without cookies. Long-pressing the app icon offers Search and
Surprise me.

Once installed, News Lite is in the phone's **Share** menu: sharing a page from Chrome (or any app)
opens `/share?title=&text=&url=` (the manifest's `share_target`), which takes the first web address in what
was shared and sends it to `/go/<link>`. An app installed before this was added picks it up when Chrome
refreshes the app (can take a day); uninstalling and reinstalling is immediate.

## Deployment on this PC

- `start_news_lite.ps1` starts `server.py` on 127.0.0.1:5101 if nothing is listening there; the
  `NewsLite-App` scheduled task runs it every 5 minutes, so it comes back after a crash or reboot.
- The `news.vtjiggy.duckdns.org` block in `C:\Users\vtjig\iptv\Caddyfile` provides HTTPS and proxies to it.
- To pick up code changes: stop the process listening on 5101, then `Start-ScheduledTask NewsLite-App`.
