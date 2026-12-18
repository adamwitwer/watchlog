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


print("\nTwo episodes in one evening (miniPRD 40)")
# The device names the series, never the episode. One week in December the
# evening key threw away the second episode of two different evenings.

t8 = Tracker()
observe(t8, title="Night Owl", pos=2000)
first = observe(t8, title="Night Owl", pos=2700)
check("an episode watched across the line is seen to cross it",
      first is not None and t8.crossed)
check("autoplay into the next episode is nothing on its own",
      observe(t8, title="Night Owl", pos=30) is None)
second = observe(t8, title="Night Owl", pos=2700)
check("...but the position falling back to the start begins a new episode",
      second is not None and t8.crossed)
check("the credits rolling on are still the same episode",
      observe(t8, title="Night Owl", pos=2900) is None)

t9 = Tracker()
check("arriving after the line, as a restart does, logs without having seen it cross",
      observe(t9, title="Night Owl", pos=2800) is not None and not t9.crossed)

t10 = Tracker()
observe(t10, title="Night Owl", pos=2200)          # resumed three quarters in
check("finishing a half-watched episode counts as crossing",
      observe(t10, title="Night Owl", pos=2700) is not None and t10.crossed)

from datetime import datetime, timezone             # noqa: E402
from types import SimpleNamespace                   # noqa: E402

from watchlog import appletv                        # noqa: E402
from watchlog.appletv import evening_key            # noqa: E402

SHOW = "Paired Show"


def finish(when, crossed, nth_expected):
    event = Tracker._event(SHOW, "Apple TV")
    event["watched_at"] = when
    event["dedup_key"] = dedup_key(SHOW, when)
    with db.connect() as conn:
        key = evening_key(conn, event, crossed)
    if key is not None:
        event["dedup_key"] = key
        db.insert_event(event)
    return key == (None if nth_expected is None else dedup_key(SHOW, when, nth_expected))


# A Wednesday in January, Eastern standard time.
check("the evening's first finish keeps the key it always had",
      finish("2027-01-14T04:35:57+00:00", True, 1))            # 11:35pm
check("a second episode fifty minutes later is kept, numbered second",
      finish("2027-01-14T05:27:28+00:00", True, 2))            # 12:27am
check("a finish five minutes after that is the same episode again",
      finish("2027-01-14T05:32:00+00:00", True, None))
check("one the listener met already past the line is not counted again",
      finish("2027-01-14T07:00:00+00:00", False, None))
check("a third, seen to cross an hour later, is third",
      finish("2027-01-14T06:40:00+00:00", True, 3))
check("the next evening starts over at one",
      finish("2027-01-15T03:00:00+00:00", True, 1))
with db.connect() as conn:
    conn.execute("UPDATE events SET hidden = 1 WHERE dedup_key = ?",
                 (dedup_key(SHOW, "2027-01-15T03:00:00+00:00"),))
check("a deleted finish still holds its number, so no key is used twice",
      finish("2027-01-15T04:00:00+00:00", True, 2))

# End to end through the listener, replaying Thursday 2026-12-17 from its log:
# an episode resumed at 78% and finished at 11:16pm, a pause, then the season
# finale from the start to 11:57pm. The second was thrown away; now it is kept.


class Clock(datetime):
    current = None

    @classmethod
    def now(cls, tz=None):
        return cls.current


real_datetime = appletv.datetime
appletv.datetime = Clock
collector = appletv.Collector()
collector._schedule_publish = lambda: None
app = SimpleNamespace(identifier=TV, name="TV")
TOTAL = 3000


def play(at, pos, state=DeviceState.Playing):
    Clock.current = datetime.fromisoformat(at)
    collector._handle(SimpleNamespace(title="Finale Show", position=pos,
                                      total_time=TOTAL, device_state=state), app)


try:
    play("2026-12-18T04:09:44+00:00", 2340)                      # 11:09pm, 78%
    play("2026-12-18T04:16:14+00:00", 2730)                      # 11:16pm, 91%
    play("2026-12-18T04:17:30+00:00", None, DeviceState.Loading)
    play("2026-12-18T04:18:14+00:00", 15)                        # the finale begins
    play("2026-12-18T04:57:14+00:00", 2730)                      # 11:57pm, 91%
    play("2026-12-18T05:01:00+00:00", 2950)                      # its credits
finally:
    appletv.datetime = real_datetime
with db.connect() as conn:
    kept = conn.execute("SELECT dedup_key FROM events WHERE title = 'Finale Show' "
                        "ORDER BY watched_at").fetchall()
check("both of Thursday's episodes are recorded, and the credits are not a third",
      [r["dedup_key"] for r in kept]
      == ["finale show|appletv|2026-12-17", "finale show|appletv|2026-12-17|2"])

print(f"\n{'ALL PASS' if not failures else str(len(failures)) + ' FAILED: ' + ', '.join(failures)}")
sys.exit(1 if failures else 0)
