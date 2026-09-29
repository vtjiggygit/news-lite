# News Lite

One ad-free, clutter-free mobile news site for several outlets, live at **https://news.vtjiggy.duckdns.org**.
The landing page lists the outlets; each one lives under its own path:

| Outlet | Path | Source | Recommendations shown under articles |
|---|---|---|---|
| Times of India | `/toi/` | timesofindia.indiatimes.com/us | TOI's "More from…" / "Featured In…" lists; has search |
| The Guardian | `/guardian/` | theguardian.com/us | "More on this story" / "Related stories" |
| CNET | `/cnet/` | news.com (redirects to CNET News) | CNET's "Related Stories" box, when the article has one; "best X" guides and deals pages open in the reader too |
| XDA Developers | `/xda/` | xda-developers.com | XDA's "Recommended" block |
| The Points Guy | `/tpg/` | thepointsguy.com | TPG's related stories, else the article tiles it recommends |
| One Mile at a Time | `/omaat/` | onemileatatime.com | none — OMAAT doesn't show recommendations under posts |

Articles have a **Next ›** button and an **Up next** card that follow the outlet's front-page order.
"Next" replaces the history entry, so Back always returns to the list, which scrolls to the last story read.

**News feed** (switch at the top of the landing page, off by default, remembered per device in the
`lite_feed` cookie): a Google News-style "For you" list mixing all outlets' front pages:

- *Top stories*: each outlet's top two stories.
- *Just in*: the newest dated stories from the last 6 hours, at most 3 per outlet.
- *Picks for you*: everything else, taken from the outlets in turns. This section skips TOI astrology.

The feed shows 100 stories in all. Stories that weren't in the feed on the device's last visit get a
**NEW** badge. Articles opened from the feed carry `?from=feed`, so their Next button and Back follow the
feed instead of the outlet's front page.

AP News isn't included: apnews.com answers every automated request with a Cloudflare bot challenge.

Left out everywhere: ads, trackers, share/comment widgets, newsletter and app promos, polls, video
embeds, galleries, credit-card offer widgets, affiliate/"shop" links and asides, sponsored and partner
posts, paywalled TOI+ stories, and affiliate product pages (CNET "best X" roundups and deals, OMAAT/TPG
credit-card reviews, the Guardian's The Filter).

## How it works

- `lite/core.py` — fetching (each outlet may make at most 60 requests/minute to its source), caching,
  the HTML cleaner, the page layout, the landing page, the PIN lock and the HTTP server.
- `lite/sites/*.py` — one module per outlet: its front page, its articles, its recommendations and
  (TOI) search.
  - TOI: the JSON its pages embed (`window.App`), plus a TOI-specific body parser (port of TOI Lite).
  - Guardian: the JSON versions of its pages (`<url>.json?dcr=true`) and its onward-content API.
  - CNET: server-rendered WordPress pages (`div.entry-content`, `.zd-related-stories`).
  - TPG: the Next.js data each page embeds; article bodies are Mobiledoc.
  - OMAAT: the WordPress REST API (`/wp-json/wp/v2/posts`).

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
in `settings.local.json` (not in git): `{"pin": "...", "cookie_key": "<generated>"}`. Changing it signs
every device out. Five wrong tries from one address lock it out for 15 minutes.

## Deployment on this PC

- `start_news_lite.ps1` starts `server.py` on 127.0.0.1:5101 if nothing is listening there; the
  `NewsLite-App` scheduled task runs it every 5 minutes, so it comes back after a crash or reboot.
- The `news.vtjiggy.duckdns.org` block in `C:\Users\vtjig\iptv\Caddyfile` provides HTTPS and proxies to it.
- To pick up code changes: stop the process listening on 5101, then `Start-ScheduledTask NewsLite-App`.
