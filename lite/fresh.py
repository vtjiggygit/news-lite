"""How fresh a story is, for the "show only the last …" picker.

A story's time is its published time. Outlets that don't date their front pages (TOI, NDTV, PCMag …) get an
estimate instead: the server reads every front page every few minutes, so a story is taken to be as old as
the read before the one it first turned up in. That errs on the old side, so the picker hides rather than
shows a story it isn't sure about. Stories already on a front page the first time its outlet is read have
no estimate and only show with "Any time". First sightings are kept in a file so a restart doesn't reset them.
"""

import json
import os
import threading
import time
from datetime import datetime, timezone

# Minutes the picker offers (0 = any time) and their labels
CHOICES = [(0, "Any time"), (30, "Last 30 min"), (60, "Last hour"), (180, "Last 3 hours"), (360, "Last 6 hours"),
           (720, "Last 12 hours"), (1440, "Last 24 hours")]
LABELS = dict(CHOICES)
SHORT = {m: label.lower().removeprefix("last ") for m, label in CHOICES}  # "hour", "3 hours" …
COOKIE = "lite_fresh"
KEEP_DAYS = 3  # a link not on its front page for this long is forgotten
SAVE_EVERY = 60


def minutes_from(value):
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return 0
    return minutes if minutes in SHORT else 0


def story_time(st):
    """(time, estimated): the published time, else the first-seen estimate, else (None, False)."""
    if st.get("published"):
        return st["published"], False
    if st.get("seen"):
        return st["seen"], True
    return None, False


def is_fresh(st, cutoff):
    """Whether the story counts as published after `cutoff` (a Unix time). Live coverage always counts."""
    when, _ = story_time(st)
    return bool(st.get("live")) or (when is not None and when.timestamp() >= cutoff)


def cutoff_for(minutes):
    return time.time() - minutes * 60 if minutes else None


def filter_front(front, cutoff):
    """(front with only fresh stories, how many were left out)."""
    if not cutoff:
        return front, 0
    sections, hidden = [], 0
    for name, stories in front.get("sections") or []:
        kept = [st for st in stories if is_fresh(st, cutoff)]
        hidden += len(stories) - len(kept)
        if kept:
            sections.append((name, kept))
    return dict(front, sections=sections), hidden


class FirstSeen:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.saved = time.time()
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        self.outlets = data.get("outlets") or {}  # slug -> when its front page was last read
        self.links = data.get("links") or {}      # link -> [first-seen estimate or None, last seen]

    def stamp(self, slug, front):
        """Note the undated stories on a front page just read, giving each a "seen" time when there's an
        estimate. Returns the front page."""
        now = time.time()
        with self.lock:
            previous = self.outlets.get(slug)
            for _, stories in front.get("sections") or []:
                for st in stories:
                    if st.get("published"):
                        continue
                    record = self.links.get(st["link"])
                    if record is None:
                        record = self.links[st["link"]] = [previous, now]
                    record[1] = now
                    if record[0]:
                        st["seen"] = datetime.fromtimestamp(record[0], timezone.utc)
            self.outlets[slug] = now
            due = now - self.saved >= SAVE_EVERY
        if due:
            self.save()
        return front

    def save(self):
        with self.lock:
            self.saved = time.time()
            old = self.saved - KEEP_DAYS * 86400
            self.links = {link: r for link, r in self.links.items() if r[1] >= old}
            data = json.dumps({"outlets": self.outlets, "links": self.links})
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, self.path)
        except OSError:
            pass  # estimates still work from memory; the next save tries again
