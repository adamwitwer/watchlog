#!/usr/bin/env python3
"""The admin surface: auth, editing details, and adding entries by hand.

Runs against a throwaway database, never the real one -- config.DB_PATH is
repointed before anything touches sqlite, so a failing test can't leave debris
in the live log.

Run: python -m tests.test_admin
"""
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watchlog import config

_tmp = tempfile.TemporaryDirectory()
config.DB_PATH = Path(_tmp.name) / "test.db"
config.ADMIN_TOKEN = config.ADMIN_TOKEN or "test-token"

from watchlog import admin, db          # noqa: E402  (after DB_PATH is repointed)
from watchlog.grouping import night_of  # noqa: E402

published, enriched = [], []
_real_push = admin.publish.push        # the stub below replaces it globally
admin.render.write_output = lambda: published.append("render")
admin.publish.push = lambda: published.append("push")
admin.enrich.enrich_pending = lambda: enriched.append(1)
# TMDb is never called: the next-episode form looks names up from this instead.
EPISODE_NAMES = {}
admin.enrich.episode_name = lambda imdb, season, episode: EPISODE_NAMES.get(
    (imdb, season, episode))

db.init()

failures = []


def check(name, condition):
    print(f"  {'PASS' if condition else 'FAIL'}  {name}")
    if not condition:
        failures.append(name)


def rows(title):
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM events WHERE title = ? ORDER BY id", (title,)
        ).fetchall()


client = admin.app.test_client()
SHOW, FILM, DAY = "Test Show", "Test Film", "2021-06-15"

# --- auth ------------------------------------------------------------------

check("the index 404s without a token", client.get("/").status_code == 404)
check("a wrong token 404s",
      client.get("/?token=nope").status_code == 404)
check("adding 404s without a token",
      client.post("/add", data={"title": SHOW, "service": "Netflix",
                                "date": DAY}).status_code == 404)
check("nothing was written by the unauthorised POST", not rows(SHOW))
check("the right token gets in",
      client.get(f"/?token={config.ADMIN_TOKEN}").status_code == 200)

client.set_cookie("watchlog_admin", config.ADMIN_TOKEN)

# --- adding ----------------------------------------------------------------

published.clear(); enriched.clear()
response = client.post("/add", data={
    "title": SHOW, "service": "Netflix", "date": DAY, "media_type": "episode",
    "season": "2", "episode": "5", "episode_title": "  The Test  ",
    "year": "2019"})
added = rows(SHOW)
check("adding redirects", response.status_code == 302)
check("one row is written", len(added) == 1)
check("the source records that it was typed", added[0]["source"] == "manual")
check("the service is kept verbatim", added[0]["service"] == "Netflix")
check("season and episode are stored",
      (added[0]["season"], added[0]["episode"]) == (2, 5))
check("the episode title is trimmed", added[0]["episode_title"] == "The Test")
check("the year is stored", added[0]["year"] == 2019)
check("it files under the night that was typed in, not the day after",
      str(night_of(added[0]["watched_at"])) == DAY)
check("enrichment runs, so the IMDb link fills itself in", enriched == [1])
check("it republishes", published == ["render", "push"])

published.clear()
response = client.post("/add", data={
    "title": SHOW, "service": "Netflix", "date": DAY, "media_type": "episode",
    "season": "2", "episode": "5"})
check("the same episode on the same night is refused", len(rows(SHOW)) == 1)
check("the refusal is explained rather than silent",
      "error=" in response.headers.get("Location", ""))
check("a refused add does not republish", published == [])

client.post("/add", data={"title": SHOW, "service": "Netflix", "date": DAY,
                          "media_type": "episode", "season": "2", "episode": "6"})
check("the next episode the same night is accepted", len(rows(SHOW)) == 2)

client.post("/add", data={
    "title": FILM, "service": "Theater", "date": DAY, "media_type": "movie",
    "season": "3", "episode": "9", "episode_title": "nonsense"})
film = rows(FILM)[0]
check("a movie is stored as a movie", film["media_type"] == "movie")
check("a movie drops season, episode and episode title",
      film["season"] is None and film["episode"] is None
      and film["episode_title"] is None)

for label, data in [
    ("a missing title is rejected", {"title": " ", "service": "N", "date": DAY}),
    ("a missing service is rejected", {"title": "X", "service": "", "date": DAY}),
    ("a bad date is rejected", {"title": "X", "service": "N", "date": "nope"}),
    ("a non-numeric season is rejected",
     {"title": "X", "service": "N", "date": DAY, "season": "two"}),
]:
    published.clear()
    response = client.post("/add", data=data)
    check(label, response.status_code == 302
          and "error=" in response.headers.get("Location", "")
          and not rows("X") and published == [])

# --- editing ---------------------------------------------------------------

target = rows(SHOW)[0]["id"]
published.clear()
client.post("/edit", data={"id": target, "season": "3", "episode": "7",
                           "episode_title": "  Renamed  "})
with db.connect() as conn:
    edited = conn.execute("SELECT * FROM events WHERE id = ?", (target,)).fetchone()
check("an edit stores season and episode",
      (edited["season"], edited["episode"]) == (3, 7))
check("an edit trims the episode title", edited["episode_title"] == "Renamed")
check("an edit republishes", published == ["render", "push"])

client.post("/edit", data={"id": target, "season": "", "episode": "",
                           "episode_title": ""})
with db.connect() as conn:
    cleared = conn.execute("SELECT * FROM events WHERE id = ?", (target,)).fetchone()
check("blank fields clear back to NULL",
      cleared["season"] is None and cleared["episode"] is None
      and cleared["episode_title"] is None)

client.post("/edit", data={"id": target, "season": "4", "episode_title": "Kept"})
published.clear()
response = client.post("/edit", data={"id": target, "season": "four"})
with db.connect() as conn:
    intact = conn.execute("SELECT * FROM events WHERE id = ?", (target,)).fetchone()
check("a rejected edit changes nothing",
      intact["season"] == 4 and intact["episode_title"] == "Kept")
check("a rejected edit does not republish", published == [])

# Moving an entry to a different day: the clock time is kept, because a play
# recorded late in the evening must not be dropped across the 4am rollover and
# filed under the wrong night.
moved_id = rows(SHOW)[0]["id"]
before = rows(SHOW)[0]["watched_at"]
client.post("/edit", data={"id": str(moved_id), "season": "4", "date": "2021-06-11"})
after = rows(SHOW)[0]["watched_at"]
check("the date can be corrected from the edit form",
      str(night_of(after)) == "2021-06-11")
check("...keeping the time of day it was actually watched",
      after[11:19] == before[11:19])

client.post("/edit", data={"id": str(moved_id), "season": "4", "date": "2021-06-11"})
check("saving the same date again changes nothing",
      rows(SHOW)[0]["watched_at"] == after)

# Plex's history still has the play at the old time. Reconcile reads it again
# within the hour, and must recognise the moved entry rather than import the
# original back -- which is exactly what happened in September.
replayed = dict(rows(SHOW)[0])
replayed.pop("id")
replayed.update(watched_at=before, original_watched_at=None)
check("reconcile does not re-import an entry that was moved away",
      db.is_duplicate(replayed))

client.post("/edit", data={"id": str(moved_id), "season": "4", "date": "2021-06-01"})
check("a second move keeps the first time, the one Plex has",
      db.is_duplicate(replayed))
check("...and the import path agrees", db.insert_event(replayed) is None)
client.post("/edit", data={"id": str(moved_id), "season": "4", "date": "2021-06-11"})

published.clear()
response = client.post("/edit", data={"id": str(moved_id), "date": "the eleventh"})
check("a date that isn't one is refused",
      "error=" in response.headers.get("Location", "")
      and rows(SHOW)[0]["watched_at"] == after and published == [])

client.post("/edit", data={"id": str(moved_id), "season": "4", "episode": "5",
                           "episode_title": "The Test", "date": DAY})
check("and it can be put back", str(night_of(rows(SHOW)[0]["watched_at"])) == DAY)


# --- an Apple TV evening, filled in by hand -----------------------------------
# The device logs a show and a time, once per evening. Typing in its numbers
# should bring the episode's title with them, and a second episode typed in for
# that evening has to land beside the device's row: in winter, night_of() cuts
# at 11pm local, so a 9pm entry and an 11:30pm finish fell either side of it and
# the evening printed as two lines with the later episode on top.

from datetime import timezone                                     # noqa: E402
from watchlog.grouping import group, local_night_of               # noqa: E402


def event(event_id):
    with db.connect() as conn:
        return conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()


def moment(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def device_row(title, watched_at, imdb_id):
    return db.insert_event({
        "watched_at": watched_at, "source": "appletv", "service": "Apple TV",
        "media_type": "episode", "title": title, "episode_title": None,
        "year": None, "season": None, "episode": None, "imdb_id": imdb_id,
        "tmdb_id": None, "hidden": 0, "raw": None,
        "dedup_key": f"{title.lower()}|appletv|{local_night_of(watched_at)}",
    })


LATE, LATE_DAY = "Late Show", "2025-12-07"
late_finish = (datetime(2025, 12, 7, 23, 30, 57).astimezone()
               .astimezone(timezone.utc).isoformat())
device_id = device_row(LATE, late_finish, "tt-late")
EPISODE_NAMES.update({("tt-late", 1, 3): "The Third", ("tt-late", 1, 4): "The Fourth",
                      ("tt-late", 1, 5): "The Fifth"})

published.clear()
client.post("/edit", data={"id": device_id, "season": "1", "episode": "4",
                           "episode_title": ""})
check("numbers typed into an Apple TV entry bring its title with them",
      event(device_id)["episode_title"] == "The Fourth")
check("...and the page is republished with it", published == ["render", "push"])

client.post("/edit", data={"id": device_id, "season": "1", "episode": "4",
                           "episode_title": "Typed Over"})
check("a title typed in wins over TMDb's", event(device_id)["episode_title"] == "Typed Over")

client.post("/edit", data={"id": device_id, "season": "1", "episode": "9",
                           "episode_title": ""})
check("when TMDb has no title the field stays empty and the numbers still save",
      event(device_id)["episode_title"] is None and event(device_id)["episode"] == 9)

client.post("/edit", data={"id": device_id, "season": "1", "episode": "4",
                           "episode_title": ""})
check("clearing the field looks it up again",
      event(device_id)["episode_title"] == "The Fourth")

client.post("/add", data={"title": LATE, "service": "Apple TV", "date": LATE_DAY,
                          "media_type": "episode", "season": "1", "episode": "3"})
third = next(r for r in rows(LATE) if r["episode"] == 3)
check("an episode added by hand gets its title looked up too",
      third["episode_title"] == "The Third")
check("an earlier episode goes just before the evening's Apple TV entry",
      moment(third["watched_at"]) < moment(late_finish))
check("...in the same night as it, not at 9pm",
      night_of(third["watched_at"]) == night_of(late_finish)
      and moment(third["watched_at"]).astimezone().hour == 23)

client.post("/add", data={"title": LATE, "service": "Apple TV", "date": LATE_DAY,
                          "media_type": "episode", "season": "1", "episode": "5",
                          "episode_title": "Mine"})
fifth = next(r for r in rows(LATE) if r["episode"] == 5)
check("a later episode goes just after it",
      moment(fifth["watched_at"]) > moment(late_finish)
      and night_of(fifth["watched_at"]) == night_of(late_finish))
check("...keeping the title that was typed", fifth["episode_title"] == "Mine")

evening = [e for e in group(db.visible_events()) if e["title"] == LATE]
check("the evening prints as one line, in episode order",
      len(evening) == 1 and evening[0]["detail"] == "S1 E3-E5"
      and evening[0]["episode_names"] == "The Third · The Fourth · Mine")

# A neighbour a few seconds past the cut: a minute before it is the night before,
# so the new episode takes the neighbour's own time rather than split the evening.
EDGE = "Edge Show"
edge_time = datetime(2025, 12, 14, 4, 0, 30, tzinfo=timezone.utc).isoformat()
edge_id = device_row(EDGE, edge_time, None)
client.post("/edit", data={"id": edge_id, "season": "2", "episode": "2"})
client.post("/add", data={"title": EDGE, "service": "Apple TV",
                          "date": str(local_night_of(edge_time)),
                          "media_type": "episode", "season": "2", "episode": "1"})
first = next(r for r in rows(EDGE) if r["episode"] == 1)
check("an entry beside one at the cut does not cross it",
      night_of(first["watched_at"]) == night_of(edge_time))
check("a show with no IMDb id saves without a title rather than failing",
      first["episode_title"] is None and event(edge_id)["episode_title"] is None)

client.post("/add", data={"title": "Lone Show", "service": "Apple TV",
                          "date": "2025-12-09", "media_type": "episode",
                          "season": "1", "episode": "1"})
lone = moment(rows("Lone Show")[0]["watched_at"]).astimezone()
check("with nothing of the show that evening, 9pm stands",
      (lone.hour, lone.minute) == (21, 0) and str(lone.date()) == "2025-12-09")

# The evening before, finished late. In winter 11:30pm Sunday and 9pm Monday
# share a group, and the page printed both evenings as one line.
SUNDAY_LATE = (datetime(2025, 12, 14, 23, 30).astimezone()
               .astimezone(timezone.utc).isoformat())
device_row("Laptop Show", SUNDAY_LATE, "tt-laptop")
client.post("/add", data={"title": "Laptop Show", "service": "Apple TV",
                          "date": "2025-12-15", "media_type": "episode",
                          "season": "1", "episode": "5"})
monday = next(r for r in rows("Laptop Show") if r["source"] == "manual")
check("an episode added the evening after a late finish groups apart from it",
      night_of(monday["watched_at"]) != night_of(SUNDAY_LATE))
check("...and still belongs to the evening that was typed in",
      str(local_night_of(monday["watched_at"])) == "2025-12-15")

# Every episode of an Apple TV evening is its own row now, so a rewatched
# ending before the next episode arrives as one. It can only be recognised once
# its numbers are typed in.
db.insert_event({
    "watched_at": "2025-11-01T20:00:00+00:00", "source": "plex", "service": "Plex",
    "media_type": "episode", "title": "Rerun Show", "episode_title": "Three",
    "year": 2025, "season": 1, "episode": 3, "imdb_id": "tt-rerun",
    "dedup_key": "rerun show|episode|1|3", "hidden": 0, "raw": None,
})
LEAD_DAY = datetime(2025, 11, 8, 21, 0).astimezone()
lead = device_row("Rerun Show", LEAD_DAY.astimezone(timezone.utc).isoformat(), "tt-rerun")
new = db.insert_event({
    "watched_at": (LEAD_DAY.replace(minute=50)).astimezone(timezone.utc).isoformat(),
    "source": "appletv", "service": "Apple TV", "media_type": "episode",
    "title": "Rerun Show", "episode_title": None, "year": None, "season": None,
    "episode": None, "imdb_id": "tt-rerun", "tmdb_id": None, "hidden": 0, "raw": None,
    "dedup_key": "rerun show|appletv|2025-11-08|2",
})
client.post("/edit", data={"id": lead, "season": "1", "episode": "3",
                           "episode_title": "Three"})
check("a repeat is left alone while the episode after it has no number",
      not event(lead)["hidden"])
client.post("/edit", data={"id": new, "season": "1", "episode": "4",
                           "episode_title": "Four"})
check("numbering the new episode hides the rewatched ending that led into it",
      event(lead)["hidden"] and not event(new)["hidden"])


# --- health ----------------------------------------------------------------
# Four moving parts, every one of them silent when it is working. These lines
# are the only thing that separates healthy from dead.

from datetime import timedelta, timezone  # noqa: E402
from watchlog import plex_history, plex_webhook   # noqa: E402

# _reconcile fans out further than this file is testing: TMDb season lengths and
# a whole library sweep. Both reach the network, and on a machine with real
# credentials -- the Pi -- the sweep imported several hundred real events into
# this throwaway database. That pushed the fixtures out of the newest 400 rows
# recent_events() returns, so a check on a fixture entry passed on a laptop with
# no Plex token and failed on the Pi. Stub them where the real _reconcile is
# restored below; render and publish are already stubbed through their shared
# module objects.
plex_history.sweep = lambda dry_run=False, accept=None: 0
admin.enrich.refresh_seasons = lambda limit=100: 0

_real_reconcile = plex_history._reconcile


def now(offset_hours=0):
    return (datetime.now(timezone.utc) + timedelta(hours=offset_hours)).isoformat()


def beat(label):
    """Look a health line up by name; the order on the page is not the contract."""
    return next(b for b in admin._health() if b["label"] == label)


def clear_meta():
    with db.connect() as conn:
        conn.execute("DELETE FROM meta")


clear_meta()
labels = [b["label"] for b in admin._health()]
check("every part of the chain gets a line, in the order the chain runs",
      labels == ["Plex webhook", "Apple TV listener polled",
                 "Last reconcile", "Last library sweep", "Last publish",
                 "Last backup", "Running code"])
check("with nothing recorded, each one reads as unknown rather than fine",
      all(b["state"] == "unknown" for b in admin._health()))

# --- reconcile -------------------------------------------------------------

# The recording itself: a success clears any standing error, a failure keeps it
# and still raises so systemd sees a failed unit.
plex_history._reconcile = lambda days=None, dry_run=False: 0
plex_history.reconcile()
check("a successful reconcile records a heartbeat",
      db.get_meta(plex_history.OK_AT) is not None)
check("a successful reconcile clears the error",
      db.get_meta(plex_history.ERROR) == "")


def boom(days=None, dry_run=False):
    raise ConnectionError("No route to host")


plex_history._reconcile = boom
raised = False
try:
    plex_history.reconcile()
except ConnectionError:
    raised = True
check("a failing reconcile still raises, so systemd marks it failed", raised)
check("a failing reconcile records why",
      "No route to host" in (db.get_meta(plex_history.ERROR) or ""))

# What the admin page makes of it.
db.set_meta(plex_history.OK_AT, now())
db.set_meta(plex_history.ERROR, "")
health = beat("Last reconcile")
check("a fresh heartbeat reads as ok", health["state"] == "ok")
check("and says how long ago", "ago" in health["text"] or "just now" in health["text"])
check("no error is shown while healthy", health["error"] is None)

db.set_meta(plex_history.OK_AT, now(-5))
db.set_meta(plex_history.ERROR, "ConnectionError: No route to host")
db.set_meta(plex_history.ERROR_AT, now(-1))
health = beat("Last reconcile")
check("a heartbeat older than the threshold reads as stale",
      health["state"] == "stale")
check("stale says plainly that something is wrong",
      "something is wrong" in health["text"])
check("stale surfaces the error", "No route to host" in health["error"])

page = client.get("/").get_data(as_text=True)
check("the stale state renders on the page", "is-stale" in page)
check("the error text renders too", "No route to host" in page)

# The hole an age check alone leaves: the most recent run blew up, but the last
# success is still inside the staleness window, so the line used to read green.
db.set_meta(plex_history.OK_AT, now(-1))
db.set_meta(plex_history.ERROR, "ConnectionError: No route to host")
db.set_meta(plex_history.ERROR_AT, now())
health = beat("Last reconcile")
check("a run that just failed reads as broken even with a recent success",
      health["state"] == "stale")
check("and says it failed rather than quoting the last success",
      "failed" in health["text"])
check("the error is shown while it is the current story",
      "No route to host" in health["error"])

db.set_meta(plex_history.OK_AT, now())
db.set_meta(plex_history.ERROR, "")
check("recovering clears the warning", beat("Last reconcile")["state"] == "ok")

# --- the Apple TV listener -------------------------------------------------
# It is silent when idle and was found wedged for 11 hours with no error, so a
# heartbeat is the only thing that separates working from stuck.

db.set_meta(config.META_APPLETV_OK, now())
check("a fresh Apple TV heartbeat reads as ok",
      beat("Apple TV listener polled")["state"] == "ok")

db.set_meta(config.META_APPLETV_OK, now(-1))
atv = beat("Apple TV listener polled")
check("an Apple TV heartbeat an hour old reads as stale", atv["state"] == "stale")
check("and says so plainly", "something is wrong" in atv["text"])

with db.connect() as conn:
    conn.execute("DELETE FROM meta WHERE key = ?", (config.META_APPLETV_OK,))
check("never having reported reads as unknown, not ok",
      beat("Apple TV listener polled")["state"] == "unknown")
db.set_meta(config.META_APPLETV_OK, now())

# --- publishing ------------------------------------------------------------
# The last link in the chain, and the one with no cadence: a week without a
# publish is a week without anything to publish, not a fault.

db.set_meta(config.META_PUBLISH_OK, now(-72))
pub = beat("Last publish")
check("a quiet three days is not a publish failure", pub["state"] == "ok")

db.set_meta(config.META_PUBLISH_ERROR, "RuntimeError: rsync failed: timed out")
db.set_meta(config.META_PUBLISH_ERROR_AT, now())
pub = beat("Last publish")
check("an attempt that failed reads as broken", pub["state"] == "stale")
check("and says it failed", "failed" in pub["text"])
check("and shows what went wrong", "rsync failed" in pub["error"])

db.set_meta(config.META_PUBLISH_OK, now())
db.set_meta(config.META_PUBLISH_ERROR, "")
check("a later success clears it", beat("Last publish")["state"] == "ok")

# The record is written inside push(), because two of its three callers swallow
# the exception and would otherwise leave a dead publisher looking healthy.
from watchlog import publish as publish_module   # noqa: E402

clear_meta()
publish_module._push = lambda local_path=None: True
_real_push()
check("a successful push records its own heartbeat",
      db.get_meta(config.META_PUBLISH_OK) is not None)


def rsync_died(local_path=None):
    raise RuntimeError("rsync failed: Connection timed out")


publish_module._push = rsync_died
raised = False
try:
    _real_push()
except RuntimeError:
    raised = True
check("a failing push still raises for its caller", raised)
check("a failing push records why",
      "Connection timed out" in (db.get_meta(config.META_PUBLISH_ERROR) or ""))
check("and the admin page turns red on it", beat("Last publish")["state"] == "stale")

# --- the Plex webhook ------------------------------------------------------
# Reconcile backfills whatever the webhook drops, so a dead webhook now has no
# visible consequence at all. What gives it away is reconcile having to recover
# anything: those are plays the webhook should have delivered.

clear_meta()
check("a webhook that has never delivered reads as unknown",
      beat("Plex webhook")["state"] == "unknown")

config.PLEX_WEBHOOK_SECRET = "test-secret"
plex_webhook.schedule_publish = lambda: None
hook = plex_webhook.app.test_client()
scrobble = {
    "event": "media.scrobble",
    "Account": {"title": config.PLEX_ACCOUNT_TITLE},
    "Metadata": {"type": "episode", "grandparentTitle": "Hook Test",
                 "title": "Pilot", "parentIndex": 1, "index": 1, "year": 2020},
}
import json as _json   # noqa: E402
hook.post("/plex/test-secret", data={"payload": _json.dumps(scrobble)})
check("an accepted scrobble is the webhook's proof of life",
      db.get_meta(config.META_WEBHOOK_OK) is not None)
check("which the admin page reads as ok", beat("Plex webhook")["state"] == "ok")

# A reconcile that recovers something is the webhook admitting it missed one.
plex_history._reconcile = _real_reconcile
plex_history._account = lambda: None
plex_history.fetch_history = lambda account=None, since=None: []
plex_history._import = lambda rows, dry_run=False: (2, 2, 0)
published.clear()
plex_history.reconcile()
check("recovering plays records that the webhook missed them",
      db.get_meta(config.META_WEBHOOK_MISSED) == "2")
web = beat("Plex webhook")
check("a recovery newer than the last delivery reads as broken",
      web["state"] == "stale")
check("and says how many it had to clean up after", "2 plays" in web["text"])
check("and when the webhook was last actually working",
      "Last live delivery" in web["error"])

scrobble["Metadata"] = dict(scrobble["Metadata"], index=2, title="Second")
hook.post("/plex/test-secret", data={"payload": _json.dumps(scrobble)})
check("a delivery after the recovery means it came back",
      beat("Plex webhook")["state"] == "ok")

plex_history._import = lambda rows, dry_run=False: (2, 0, 0)
db.set_meta(config.META_WEBHOOK_MISSED_AT, "")
plex_history.reconcile()
check("a reconcile that finds nothing new says nothing about the webhook",
      beat("Plex webhook")["state"] == "ok")

# --- correcting a bad match ------------------------------------------------
# TMDb search takes the most popular result, which is sometimes the wrong show.
# The correction is against the title, so it fixes every entry for that show.

from watchlog.grouping import normalize as _normalize   # noqa: E402

# Two months apart: the spellings normalise to one dedup key, so a night or two
# between them would make the second look like a duplicate of the first.
for spelling, day in (("The Wrong Show", "2024-05-01"), ("Wrong Show", "2024-07-01")):
    db.insert_event({
        "watched_at": f"{day}T20:00:00+00:00",
        "source": "test", "service": "Plex", "media_type": "episode",
        "title": spelling, "episode_title": None, "year": 2015,
        "season": 1, "episode": 1, "imdb_id": "tt0000001", "tmdb_id": "999",
        "dedup_key": f"{_normalize(spelling)}|episode|1|1", "hidden": 0,
        "raw": None,
    })

published.clear()
response = client.post("/match", data={"title": "The Wrong Show",
                                       "imdb_id": "tt9876543", "year": "2024"})
fixed = rows("The Wrong Show") + rows("Wrong Show")
check("fixing a match redirects", response.status_code == 302)
check("every entry for that show is repointed",
      all(r["imdb_id"] == "tt9876543" for r in fixed))
check("including a different spelling that normalises the same",
      len(fixed) == 2)
check("the year is corrected too", all(r["year"] == 2024 for r in fixed))
check("the stale tmdb id is dropped rather than left pointing at the wrong show",
      all(r["tmdb_id"] is None for r in fixed))
check("fixing a match republishes", published == ["render", "push"])

with db.connect() as conn:
    pinned = conn.execute("SELECT * FROM titles WHERE norm_title = ?",
                          (_normalize("The Wrong Show"),)).fetchone()
check("the title cache is corrected, so the next entry resolves right",
      pinned["imdb_id"] == "tt9876543")
check("and pinned, which is the first thing to ever set locked",
      pinned["locked"] == 1)

published.clear()
response = client.post("/match", data={"title": "The Wrong Show",
                                       "imdb_id": "tt123", "year": "2024"})
check("a malformed IMDb id is rejected",
      "error=" in response.headers.get("Location", ""))
check("and changes nothing",
      rows("The Wrong Show")[0]["imdb_id"] == "tt9876543" and published == [])

client.post("/match", data={"title": "The Wrong Show", "imdb_id": "", "year": ""})
check("blanking the id removes the link rather than restoring the bad one",
      rows("The Wrong Show")[0]["imdb_id"] is None)

client.delete_cookie("watchlog_admin")
response = client.post("/match", data={"title": "The Wrong Show",
                                       "imdb_id": "tt1111111"})
check("fixing a match 404s without a token", response.status_code == 404)
client.set_cookie("watchlog_admin", config.ADMIN_TOKEN)

# --- standouts ---------------------------------------------------------------
# One bit, set per episode, kept rare on purpose. The only thing in the log
# that is a judgement rather than something a sensor observed.

print("\nstandouts")

target = rows(SHOW)[0]["id"]
published.clear()
client.post("/standout", data={"id": str(target), "on": "1"})
check("an episode can be marked",
      rows(SHOW)[0]["standout"] == 1)
check("marking republishes, so the page shows it", published == ["render", "push"])

published.clear()
client.post("/standout", data={"id": str(target), "on": "0"})
check("and unmarked again, as easily", rows(SHOW)[0]["standout"] == 0)
check("unmarking republishes too", published == ["render", "push"])

published.clear()
response = client.post("/standout", data={"id": "not-a-number", "on": "1"})
check("a malformed id is refused rather than crashing",
      response.status_code == 302 and "error=" in response.headers.get("Location", ""))
check("...and changes nothing", published == [])

client.delete_cookie("watchlog_admin")
check("marking 404s without a token",
      client.post("/standout", data={"id": str(target), "on": "1"}).status_code == 404)
client.set_cookie("watchlog_admin", config.ADMIN_TOKEN)

client.post("/standout", data={"id": str(target), "on": "1"})
page = client.get("/").get_data(as_text=True)
check("the toggle is offered on every entry", 'action="/standout"' in page)
check("a marked entry says so in its summary", "Standout ✦" in page)
client.post("/standout", data={"id": str(target), "on": "0"})

# The note: the only thing in this database a person actually composed, so the
# rules around losing it matter more than the rules around setting it.
NOTE = "  Sinestro as the reveal, and that damn box.  "
client.post("/standout", data={"id": str(target), "on": "1", "note": NOTE})
check("a note is stored with the mark",
      rows(SHOW)[0]["standout_note"] == NOTE.strip())

client.post("/standout", data={"id": str(target), "on": "0", "note": NOTE})
check("un-marking keeps the writing, because un-marking is one click and "
      "writing is not", rows(SHOW)[0]["standout_note"] == NOTE.strip())
check("...even though the mark itself is gone", rows(SHOW)[0]["standout"] == 0)

client.post("/standout", data={"id": str(target), "on": "1", "note": NOTE})
check("re-marking brings the note back with it",
      rows(SHOW)[0]["standout"] == 1
      and rows(SHOW)[0]["standout_note"] == NOTE.strip())

client.post("/standout", data={"id": str(target), "on": "1", "note": "   "})
check("a note cleared on purpose is cleared",
      rows(SHOW)[0]["standout_note"] is None)

client.post("/standout", data={"id": str(target), "on": "1", "note": "x" * 900})
check("an overlong note is capped rather than refused",
      len(rows(SHOW)[0]["standout_note"]) == 500)

client.post("/standout", data={"id": str(target), "on": "1", "note": NOTE})
page = client.get("/").get_data(as_text=True)
check("the note comes back pre-filled, so editing is not retyping",
      'value="%s"' % NOTE.strip() in page)
check("both buttons are offered once something is marked",
      'value="0">Unmark' in page and 'value="1">Save' in page)

client.post("/standout", data={"id": str(target), "on": "0", "note": ""})


# --- renaming a show --------------------------------------------------------
# A show spelled two ways is two shows to anything that counts them. The fix
# has to reach every spelling at once, and must not reach past the media type.

for spelling, day, kind in (
    ("SPLIT SHOW", "2024-09-01", "episode"),
    ("Split Show", "2024-11-01", "episode"),
    # Same normalised key as the show above once the article is stripped, but a
    # film. Renaming the show must leave this alone.
    ("The Split Show", "2024-10-01", "movie"),
):
    db.insert_event({
        "watched_at": f"{day}T20:00:00+00:00", "source": "test", "service": "Plex",
        "media_type": kind, "title": spelling,
        "episode_title": None, "year": 2024,
        "season": 1 if kind == "episode" else None,
        "episode": 1 if kind == "episode" else None,
        "dedup_key": f"{spelling}|{day}",
    })

def titles_now():
    with db.connect() as conn:
        return sorted(r["title"] for r in conn.execute(
            "SELECT DISTINCT title FROM events WHERE title LIKE '%plit Show%'"
            " OR title LIKE '%PLIT SHOW%'"))

check("the log starts with the show spelled two ways, plus a film",
      titles_now() == ["SPLIT SHOW", "Split Show", "The Split Show"])

published.clear()
client.post("/rename", data={"title": "SPLIT SHOW", "new_title": "Split Show",
                             "media_type": "episode"})
check("both spellings of the show collapse into one",
      titles_now() == ["Split Show", "The Split Show"])
check("the film that shares the normalised key is untouched",
      "The Split Show" in titles_now())
check("renaming republishes", published == ["render", "push"])

client.post("/rename", data={"title": "Split Show", "new_title": "Split Show",
                             "media_type": "episode"})
check("renaming to the same title is refused rather than counted as a change",
      titles_now() == ["Split Show", "The Split Show"])

client.post("/rename", data={"title": "Split Show", "new_title": "",
                             "media_type": "episode"})
check("an empty title is refused", titles_now() == ["Split Show", "The Split Show"])

# A typo does not normalise to the thing it was meant to be, so it can only
# ever rename itself -- which is exactly right.
db.insert_event({
    "watched_at": "2024-12-01T20:00:00+00:00", "source": "test", "service": "Plex",
    "media_type": "episode", "title": "Spilt Show", "episode_title": None,
    "year": 2024, "season": 1, "episode": 9, "dedup_key": "typo|2024-12-01",
})
client.post("/rename", data={"title": "Spilt Show", "new_title": "Split Show",
                             "media_type": "episode"})
with db.connect() as conn:
    gone = conn.execute(
        "SELECT COUNT(*) n FROM events WHERE title = 'Spilt Show'").fetchone()["n"]
check("a typo can be renamed even though it normalises to nothing else", gone == 0)

client.delete_cookie("watchlog_admin")
response = client.post("/rename", data={"title": "Split Show",
                                        "new_title": "Nope", "media_type": "episode"})
check("renaming 404s without a token", response.status_code == 404)
client.set_cookie("watchlog_admin", config.ADMIN_TOKEN)


# --- the next episode --------------------------------------------------------
# A series watched where no sensor can see it: each episode used to mean typing
# the same show, service and season again. The link fills the add form in; the
# Add button still does the adding.

import re                                                         # noqa: E402

def form_value(page, name):
    found = re.search(r'name="%s"[^>]*?value="([^"]*)"' % name, page, re.S)
    return found.group(1) if found else None

NEXT = "Next Up Show"
for episode, day in ((1, "2026-08-01"), (2, "2026-08-02"), (3, "2026-08-03")):
    db.insert_event({
        "watched_at": f"{day}T20:00:00+00:00", "source": "manual", "service": "Netflix",
        "media_type": "episode", "title": NEXT, "episode_title": f"E{episode}",
        "year": 2025, "season": 2, "episode": episode, "imdb_id": "tt-next",
        "dedup_key": f"next up show|episode|2|{episode}",
    })
EPISODE_NAMES[("tt-next", 2, 4)] = "The Fourth One"
first_id = rows(NEXT)[0]["id"]

published.clear()
page = client.get(f"/?next={first_id}").get_data(as_text=True)
check("every episode entry offers the link", 'class="nextep"' in page)
check("following it opens the add form", '<details class="add" id="add" open>' in page)
check("...with the show filled in", form_value(page, "title") == NEXT)
check("...and the service it was last watched on", form_value(page, "service") == "Netflix")
check("...and the same season", form_value(page, "season") == "2")
check("...and the episode after the latest one logged, even from an older entry",
      form_value(page, "episode") == "4")
check("...and that episode's title, looked up", form_value(page, "episode_title")
      == "The Fourth One")
check("...and the year", form_value(page, "year") == "2025")
check("just opening the form writes nothing and publishes nothing",
      len(rows(NEXT)) == 3 and published == [])

EPISODE_NAMES.clear()
page = client.get(f"/?next={first_id}").get_data(as_text=True)
check("when TMDb has no title the field is simply left empty",
      form_value(page, "episode_title") == "" and form_value(page, "episode") == "4")

db.set_season_lengths("tt-next", {2: 3})
page = client.get(f"/?next={first_id}").get_data(as_text=True)
check("at the end of a season it moves on to the next one",
      (form_value(page, "season"), form_value(page, "episode")) == ("3", "1"))

film_id = rows(FILM)[0]["id"]
page = client.get(f"/?next={film_id}").get_data(as_text=True)
check("a film has no next episode, so the form stays closed",
      '<details class="add" id="add" open>' not in page)
page = client.get("/?next=99999").get_data(as_text=True)
check("an unknown entry is ignored rather than an error",
      '<details class="add" id="add" open>' not in page)
page = client.get("/?next=nope").get_data(as_text=True)
check("so is something that isn't an id at all",
      '<details class="add" id="add" open>' not in page)
check("with no request, the form is not pre-filled",
      form_value(client.get("/").get_data(as_text=True), "title") == "")

client.delete_cookie("watchlog_admin")
check("the pre-filled page 404s without a token",
      client.get(f"/?next={first_id}").status_code == 404)
client.set_cookie("watchlog_admin", config.ADMIN_TOKEN)


# --- running the current code ------------------------------------------------
# The question none of the other lines can ask. A service running three-week-old
# code is running perfectly: it publishes, it answers, it records its heartbeat.
# It just quietly undoes whatever changed in between.

from datetime import timedelta                                  # noqa: E402

print('\nrunning the current code')

changed = admin._code_changed_at()


def started_at(when, units=None):
    for unit, key in config.META_STARTED.items():
        if units is None or unit in units:
            db.set_meta(key, when.isoformat())


started_at(changed + timedelta(minutes=5))
beat = admin._code_beat()
check("services started after the last edit read ok", beat["state"] == "ok")
check("...and say so plainly", "current code" in beat["text"])

started_at(changed - timedelta(days=3), {"watchlog-webhook"})
beat = admin._code_beat()
check("a service older than the code is flagged", beat["state"] == "stale")
check("...and named, so you know which one to restart",
      "watchlog-webhook" in beat["text"])
check("...with the instruction, singular", beat["text"].endswith("restart it"))

started_at(changed - timedelta(days=1), {"watchlog-appletv"})
beat = admin._code_beat()
check("two stale services are both named",
      "watchlog-appletv" in beat["text"] and "watchlog-webhook" in beat["text"])
check("...and the instruction turns plural", beat["text"].endswith("restart them"))

with db.connect() as conn:
    conn.execute("DELETE FROM meta")
beat = admin._code_beat()
check("a service that never reported reads unknown rather than fine",
      beat["state"] == "unknown")

db.record_start("watchlog-admin")
check("a service records its start when it boots",
      db.get_meta(config.META_STARTED["watchlog-admin"]) is not None)
check("an unrecognised unit is ignored rather than crashing a boot",
      db.record_start("watchlog-nonexistent") is None)

# The reason only .py files count: Jinja reloads templates on change by itself,
# so a stale process still renders the newest markup -- which is exactly what
# made this failure so quiet.
check("only Python files decide whether the code has moved",
      admin._code_changed_at() == max(
          (__import__("datetime").datetime.fromtimestamp(f.stat().st_mtime,
                                                         __import__("datetime").timezone.utc)
           for f in (config.ROOT / "watchlog").glob("*.py"))))

started_at(changed + timedelta(minutes=5))


# --- the page itself -------------------------------------------------------

page = client.get("/").get_data(as_text=True)
check("the add form is rendered", 'action="/add"' in page)
check("the service suggestions are offered", "Prime Video" in page)
check("every service a sensor writes can also be typed, spelled the same way",
      all(f'<option value="{name}">' in page
          for name in config.APPLETV_APPS.values()))
check("the date defaults to today",
      datetime.now().astimezone().date().isoformat() in page)
check("the match form is rendered", 'action="/match"' in page)
check("the rename form is rendered", 'action="/rename"' in page)
check("each entry shows what it resolved to", "no IMDb match" in page
      or "imdb.com/title/" in page)
check("the edit form is offered for single-event entries",
      'name="episode_title"' in page)
check("...with the date it currently has, so moving it is not retyping it",
      re.search(r'name="date" value="\d{4}-\d{2}-\d{2}"', page) is not None)
check("an error is shown when one is passed back",
      "must be a whole number"
      in client.get("/?error=season+must+be+a+whole+number").get_data(as_text=True))

print(f"\n{'ALL PASS' if not failures else str(len(failures)) + ' FAILED: ' + ', '.join(failures)}")
sys.exit(1 if failures else 0)
