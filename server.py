#!/usr/bin/env python3
"""News Lite: ad-free mobile readers for Times of India, The Guardian, CNET (news.com), The Points Guy
and One Mile at a Time, on one site. "/" lists the outlets; each lives under /<slug>/.

NEWS_LITE_HOST sets the bind address (default 127.0.0.1, i.e. only reachable through Caddy) and
NEWS_LITE_PORT the port (default 5101).
"""

import os

from lite.core import serve
from lite.sites import SITES


def main():
    serve([cls() for cls in SITES], os.environ.get("NEWS_LITE_HOST", "127.0.0.1"),
          int(os.environ.get("NEWS_LITE_PORT", "5101")))


if __name__ == "__main__":
    main()
