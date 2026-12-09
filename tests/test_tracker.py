#!/usr/bin/env python3
"""Tracker rules, exercised without an Apple TV.

Run: python -m tests.test_tracker
"""
import math
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The dedup-key cases are about where an Eastern evening ends, so they pin the
# zone rather than inherit whatever the machine running them uses.
os.environ["TZ"] = "America/New_York"
time.tzset()

from pyatv.const import DeviceState

from watchlog import config
from watchlog.appletv import Tracker, dedup_key

_tmp = tempfile.TemporaryDirectory()
config.DB_PATH = Path(_tmp.name) / "test.db"

from watchlog import db                              # noqa: E402

TV = "com.apple.TVWatchList"
PLEX = "com.plexapp.plex"
NETFLIX = "com.netflix.Netflix"

failures = []


def check(name, condition):
    print(f"  {'PASS' if condition else 'FAIL'}  {name}")
    if not condition:
        failures.append(name)


def observe(tracker, app=TV, title="Dark Matter", pos=0, total=2917,
            state=DeviceState.Playing):
    return tracker.observe(app, "TV", title, pos, total, state)


print("Tracker")

t = Tracker()
check("below threshold logs nothing", observe(t, pos=1000) is None)
check("at 89% logs nothing", observe(t, pos=int(2917 * 0.89)) is None)
# int() truncation lands at 89.99%, which must NOT trip the threshold.
check("at 89.99% logs nothing", observe(t, pos=int(2917 * 0.90)) is None)

event = observe(t, pos=math.ceil(2917 * 0.90))
check("at 90% produces an event", event is not None)
check("event is attributed to Apple TV", event and event["service"] == "Apple TV")
check("event carries no episode numbers", event and event["season"] is None)
check("event groups as an episode", event and event["media_type"] == "episode")

check("does not log the same session twice", observe(t, pos=2900) is None)

t2 = Tracker()
check("Plex is ignored (its webhook covers it)",
      observe(t2, app=PLEX, pos=2900) is None)

t3 = Tracker()
check("Netflix is ignored (reports nothing usable)",
      observe(t3, app=NETFLIX, title=None, pos=None, total=None) is None)

t4 = Tracker()
observe(t4, title="Show A", pos=2900)
event_b = observe(t4, title="Show B", pos=2900)
check("a new title starts a new session", event_b is not None)
check("the new event is the new title", event_b and event_b["title"] == "Show B")

t5 = Tracker()
observe(t5, pos=2900)
observe(t5, state=DeviceState.Idle)
check("idle resets, so a rewatch can log again", observe(t5, pos=2900) is not None)

t6 = Tracker()
check("missing duration logs nothing (Netflix's shape)",
      observe(t6, total=None, pos=None) is None)

t7 = Tracker()
a = observe(t7, title="Dark Matter", pos=2900)
t7.reset()
b = observe(t7, title="Dark Matter", pos=2900)
check("same title, same night, shares a dedup key",
      a and b and a["dedup_key"] == b["dedup_key"])
check("dedup key includes the night, so consecutive nights differ",
      a and "appletv" in a["dedup_key"] and len(a["dedup_key"].split("|")) == 3)

print("\nDedup key: the evening is local, cut at 4am")

# A Sunday and Monday in January, Eastern standard time (UTC-5).
SUNDAY_LATE = "2027-01-11T04:27:00+00:00"     # Sun 11:27pm
MONDAY_1AM = "2027-01-11T06:30:00+00:00"      # Mon 1:30am, still Sunday's evening
MONDAY_EVENING = "2027-01-12T02:50:00+00:00"  # Mon 9:50pm
SUMMER_1230AM = "2026-07-10T04:30:00+00:00"   # Fri 12:30am EDT (UTC-4)

check("a finish after 11pm in winter stays on its own evening",
      dedup_key("Night Owl", SUNDAY_LATE).endswith("|2027-01-10"))
check("a finish after midnight belongs to the evening before",
      dedup_key("Night Owl", MONDAY_1AM) == dedup_key("Night Owl", SUNDAY_LATE))
check("the next evening gets a key of its own",
      dedup_key("Night Owl", MONDAY_EVENING).endswith("|2027-01-11"))
check("after midnight in summer belongs to the evening before",
      dedup_key("Night Owl", SUMMER_1230AM).endswith("|2026-07-09"))

# The failure end to end: late Sunday was recorded, then Monday was refused as
# its duplicate, because both keys said Monday and 22 hours is inside the window.
db.init()


def recorded(when):
    event = Tracker._event("Night Owl", "Apple TV+")
    event["watched_at"] = when
    event["dedup_key"] = dedup_key("Night Owl", when)
    return db.insert_event(event) is not None


check("late Sunday is recorded", recorded(SUNDAY_LATE))
check("and Monday evening is not mistaken for it", recorded(MONDAY_EVENING))
check("while a second play on Monday evening still is",
      not recorded("2027-01-12T03:40:00+00:00"))

print(f"\n{'ALL PASS' if not failures else str(len(failures)) + ' FAILED: ' + ', '.join(failures)}")
sys.exit(1 if failures else 0)
