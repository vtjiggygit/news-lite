# News Lite

Ad-free, clutter-free mobile readers for four news sites, in the same style as TOI Lite:

| Reader | Source | Planned address | Port | Recommendations shown under articles |
|---|---|---|---|---|
| News Lite | news.com → CNET News | news.vtjiggy.duckdns.org | 5101 | CNET's "Related Stories" box (when the article has one) |
| OMAAT Lite | onemileatatime.com | omat.vtjiggy.duckdns.org | 5102 | none — OMAAT doesn't show recommendations under posts |
| TPG Lite | thepointsguy.com | tpg.vtjiggy.duckdns.org | 5103 | TPG's related stories, else the article tiles it recommends |
| Guardian Lite | theguardian.com/us | guardian.vtjiggy.duckdns.org | 5104 | "More on this story" / "Related stories" |

AP News isn't included: apnews.com answers every automated request with a Cloudflare bot challenge.

Left out everywhere: ads, trackers, share/comment widgets, newsletter and app promos, video embeds,
galleries, credit-card offer widgets, affiliate/"shop" links, sponsored and partner posts, and
affiliate product pages (CNET "best X" roundups and deals, OMAAT/TPG credit-card reviews, Guardian's The Filter).

## How it works

- `lite/core.py` — fetching (with a per-site cap of 60 requests/minute to the source), caching,
  the HTML cleaner, the page layout, the PIN lock and the HTTP server.
- `lite/sites/*.py` — one module per source: its front page, its articles and its recommendations.
  - CNET: server-rendered WordPress pages (`div.entry-content`, `.zd-related-stories`).
  - OMAAT: the WordPress REST API (`/wp-json/wp/v2/posts`).
  - TPG: the Next.js data each page embeds; article bodies are Mobiledoc.
  - Guardian: the JSON versions of its pages (`<url>.json?dcr=true`) and its onward-content API.

## Run

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python server.py            # all four on 127.0.0.1:5101-5104
.venv\Scripts\python server.py guardian   # just one
```

`NEWS_LITE_HOST` sets the bind address and `NEWS_LITE_PORT_BASE` the port base (ports are base+1..4).

### PIN

Same PIN lock as TOI Lite: every page asks for it until the device has entered it once (then a signed,
HttpOnly cookie remembers the device for 400 days). The PIN lives in `settings.local.json` (not in git):
`{"pin": "...", "cookie_key": "<generated>"}`. Changing it signs every device out.

## Deploying (not done yet)

1. Register the supervisor like TOI Lite's:
   `start_news_lite.ps1` starts `server.py` on 127.0.0.1:5101-5104 if nothing is listening on 5101;
   run it from a `NewsLite-App` scheduled task every 5 minutes.
2. Add to `C:\Users\vtjig\iptv\Caddyfile` (then `caddy reload`):

```
news.vtjiggy.duckdns.org {
	header Strict-Transport-Security "max-age=31536000"
	encode zstd gzip
	reverse_proxy 127.0.0.1:5101
}
omat.vtjiggy.duckdns.org { ... reverse_proxy 127.0.0.1:5102 }
tpg.vtjiggy.duckdns.org { ... reverse_proxy 127.0.0.1:5103 }
guardian.vtjiggy.duckdns.org { ... reverse_proxy 127.0.0.1:5104 }
```
