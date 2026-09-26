#!/usr/bin/env python3
"""Ad-free mobile readers for CNET (news.com), One Mile at a Time, The Points Guy and The Guardian.

Each site gets its own port: NEWS_LITE_PORT_BASE + 1..4 (default 5101-5104) in the order
news, omat, tpg, guardian. NEWS_LITE_HOST sets the bind address (default 127.0.0.1, i.e. only
reachable through Caddy). Pass site keys to run a subset:  python server.py guardian tpg
"""

import os
import sys

from lite.core import serve
from lite.sites import SITES


def main():
    host = os.environ.get("NEWS_LITE_HOST", "127.0.0.1")
    base = int(os.environ.get("NEWS_LITE_PORT_BASE", "5100"))
    wanted = set(sys.argv[1:])
    unknown = wanted - {s.key for s in SITES}
    if unknown:
        sys.exit(f"unknown site(s): {', '.join(sorted(unknown))}; choose from {', '.join(s.key for s in SITES)}")
    serve([(cls(), base + i) for i, cls in enumerate(SITES, 1) if not wanted or cls.key in wanted], host)


if __name__ == "__main__":
    main()
