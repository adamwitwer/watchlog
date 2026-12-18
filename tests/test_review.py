#!/usr/bin/env python3
"""The year in review: what a year adds up to, and what it refuses to say.

The things worth testing are the ones a reader would take on trust: the counts,
which seasons are called finished and how, that nothing is ever called
abandoned, and that a finished year stops changing once it is over.

Runs against a throwaway database, never the real one. Every title is made up:
the repo is public and the watch history is not.

Run: python -m tests.test_review
"""
import os
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

# One case is about a finish after the winter cut, so the zone is pinned
# rather than inherited from whatever machine runs this.
os.environ["TZ"] = "America/New_York"
time.tzset()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watchlog import config

_tmp = tempfile.TemporaryDirectory()
config.DB_PATH = Path(_tmp.name) / "test.db"
config.OUT_PATH = Path(_tmp.name) / "out" / "watchlog.html"
config.JSON_PATH = Path(_tmp.name) / "out" / "watchlog.json"

from watchlog import db, publish, render, review   # noqa: E402

failures = []


def check(name, condition):
    print(f"  {'PASS' if condition else 'FAIL'}  {name}")
    if not condition:
        failures.append(name)


db.init()
_n = 0


def add(day, title, season=None, episode=None, kind="episode", source="plex",
        imdb_id=None, year=None, standout=0, note=None, hidden=0, at="17:00:00"):
    """One event, by default at 17:00 UTC: midday on the day named."""
    global _n
    _n += 1
    db.insert_event({
        "watched_at": f"{day}T{at}+00:00", "source": source,
        "service": "Apple TV" if source == "appletv" else "Plex",
        "media_type": kind, "title": title, "episode_title": f"Part {episode}",
        "year": year, "season": season, "episode": episode, "imdb_id": imdb_id,
        "dedup_key": f"test|{_n}", "standout": standout, "standout_note": note,
        "hidden": hidden,
    })


# Devoured: four episodes over two nights in a row.
for day, ep in (("2026-06-10", 1), ("2026-06-10", 2), ("2026-06-11", 3), ("2026-06-11", 4)):
    add(day, "Quick Show", 1, ep, imdb_id="tt-quick")
db.set_season_lengths("tt-quick", {1: 4})

# Devoured, the last episode finished at 11:57pm. The winter cut files that
# under the next night; the log prints the day it was watched, and so must this.
add("2026-11-03", "Late Finish Show", 1, 1, imdb_id="tt-latefinish")
add("2026-11-05", "Late Finish Show", 1, 2, imdb_id="tt-latefinish", at="04:57:00")
db.set_season_lengths("tt-latefinish", {1: 2})

# Weekly, never late: a week apart every time.
for day, ep in (("2026-03-02", 1), ("2026-03-09", 2), ("2026-03-16", 3), ("2026-03-23", 4)):
    add(day, "Weekly Show", 2, ep, imdb_id="tt-weekly",
        standout=1 if ep == 3 else 0, note="**Huge** *twist*" if ep == 3 else None)
db.set_season_lengths("tt-weekly", {2: 4})

# Weekly, but fell behind once: a 20-day gap.
for day, ep in (("2026-04-01", 1), ("2026-04-08", 2), ("2026-04-15", 3), ("2026-05-05", 4)):
    add(day, "Late Show", 1, ep, imdb_id="tt-late")
db.set_season_lengths("tt-late", {1: 4})

# Started last year, finished this one.
add("2025-12-20", "Spanning Show", 1, 1, imdb_id="tt-span")
add("2025-12-27", "Spanning Show", 1, 2, imdb_id="tt-span")
add("2026-01-03", "Spanning Show", 1, 3, imdb_id="tt-span")
db.set_season_lengths("tt-span", {1: 3})

# One episode of eight, in February, never again: stats calls this abandoned.
add("2026-02-14", "Dropped Show", 1, 1, imdb_id="tt-dropped")
db.set_season_lengths("tt-dropped", {1: 8})

# Five episodes of a season TMDb has no length for.
for day, ep in (("2026-07-01", 1), ("2026-07-02", 2), ("2026-07-03", 3),
                ("2026-07-04", 4), ("2026-07-05", 5)):
    add(day, "Unknown Show", 1, ep, imdb_id="tt-unknown")

# Still airing in December, two of ten -- and an Apple TV night beside it that
# has not been given its season number yet.
add("2026-12-05", "Ongoing Show", 1, 1, imdb_id="tt-ongoing")
add("2026-12-06", "Ongoing Show", 1, 2, imdb_id="tt-ongoing")
add("2026-12-08", "Ongoing Show", source="appletv", imdb_id="tt-ongoing")
db.set_season_lengths("tt-ongoing", {1: 10}, airing_season=1)

# A title that needs escaping, and the Apple TV's first appearance: September.
add("2026-09-12", "Angle <Bracket> Show", 1, 1, source="appletv", imdb_id="tt-angle")

add("2026-02-20", "Test Film A", kind="movie", year=2025, imdb_id="tt-film-a")
add("2026-08-01", "Test Film B", kind="movie", year=2026, imdb_id="tt-film-b",
    standout=1, note="Loved it")
add("2026-08-02", "Deleted Film", kind="movie", year=2026, hidden=1)

# Next year: never part of this year's page.
add("2027-01-04", "Ongoing Show", 1, 3, imdb_id="tt-ongoing")

DEC = date(2026, 12, 17)
r = review.year_review(2026, today=DEC)

print("counting the year")
episodes_2026 = 4 + 2 + 4 + 4 + 1 + 1 + 5 + 3 + 1
check("every episode watched in the year is counted, and none from either side",
      r["episodes"] == episodes_2026)
check("shows are counted once each, however many seasons or nights",
      r["shows"] == 9)
check("films are counted, and a deleted one is not", r["films"] == 2)
check("nights are distinct evenings, not events",
      r["nights"] == len({"06-10", "06-11", "03-02", "03-09", "03-16", "03-23", "04-01",
                          "04-08", "04-15", "05-05", "01-03", "02-14", "07-01", "07-02",
                          "07-03", "07-04", "07-05", "12-05", "12-06", "12-08", "09-12",
                          "02-20", "08-01", "11-03", "11-05"}))
check("the days out of the year run to today while it is going",
      r["days"] == (DEC - date(2026, 1, 1)).days + 1)
check("it says the year is not over", not r["complete"] and r["through"] == "December 17")

print("\nthe shape of it")
check("the months add up to everything counted",
      sum(m["count"] for m in r["months"]) == r["episodes"] + r["films"])
check("the busiest month is July, with five",
      r["busiest"]["name"] == "July" and r["busiest"]["count"] == 5)
check("only one month carries the peak label",
      sum(m["peak"] for m in r["months"]) == 1)
check("the biggest night is two episodes of one show, the earlier of the ties",
      r["biggest_night"] == {"count": 2, "date": "June 10", "title": "Quick Show"})
check("the longest run is five nights in a row",
      r["run"] == {"length": 5, "dates": "July 1\u20135"})

print("\nseasons")
groups = dict(r["groups"])
devoured = [s["title"] for s in groups.get("Devoured", [])]
weekly = {s["title"]: s["line"] for s in groups.get("Week by week", [])}
check("a season watched over two nights in a row is devoured",
      devoured == ["Quick Show", "Late Finish Show"])
check("a season finished at 11:57pm ends on the day the log prints",
      groups["Devoured"][1]["line"] == "2 episodes in 2 nights, November 3\u20134")
check("...and says how", groups["Devoured"][0]["line"] == "4 episodes in 2 nights, June 10\u201311")
check("a season a week apart every time never missed a week",
      weekly.get("Weekly Show") == "4 episodes, March \u00b7 never missed a week")
check("one that fell three weeks behind does not say so",
      weekly.get("Late Show") == "4 episodes, April to May")
check("a season begun last year names the year it started in",
      weekly.get("Spanning Show")
      == "3 episodes, December 2025 to January \u00b7 never missed a week")
check("finished seasons are in the order they were finished",
      [s["title"] for s in r["finished"]] ==
      ["Spanning Show", "Weekly Show", "Late Show", "Quick Show", "Late Finish Show"])
check("a finished season carries its standouts",
      next(s for s in r["finished"] if s["title"] == "Weekly Show")["standouts"] == 1)

going = {s["title"]: s["line"] for s in r["going"]}
check("a season under way says how far, and that it is still airing",
      going == {"Ongoing Show": "2 of 10 \u00b7 still airing"})

also = [(s["title"], s["label"], s["line"]) for s in r["also"]]
check("seasons with no verdict are listed without one",
      ("Dropped Show", "S1", "1 episode") in also
      and ("Unknown Show", "S1", "5 episodes") in also)
check("an Apple TV night with no season beside a numbered one is not listed twice",
      not any(title == "Ongoing Show" for title, _, _ in also))

print("\nthe rest")
check("standouts are in the order they were watched, films included",
      [(s["title"], s["detail"]) for s in r["standouts"]]
      == [("Weekly Show", "S2 E3"), ("Test Film B", None)])
check("films are in the order they were watched",
      [f["title"] for f in r["film_list"]] == ["Test Film A", "Test Film B"])
check("a film marked as a standout is flagged", r["film_list"][1]["standout"])
check("the Apple TV's late start is noted", r["apple_tv_from"] == "September")

html = render.build_review(2026)
print("\nthe page")
check("it never calls anything abandoned", "abandon" not in html.lower())
check("titles are escaped", "Angle &lt;Bracket&gt; Show" in html and "<Bracket>" not in html)
check("a standout note keeps its emphasis",
      "<strong>Huge</strong> <em>twist</em>" in html)
check("the month strip has a table view for anyone who would rather read numbers",
      "<th scope=\"row\">July</th><td>5</td>" in html)
check("while the year is going it says so", "Still going" in html and "The year so far" in html)

print("\na finished year stands still")
later = review.year_review(2026, today=date(2027, 3, 1))
check("next year's episodes are not counted", later["episodes"] == episodes_2026)
check("it is marked complete", later["complete"] and later["days"] == 365)
check("a season quiet since December is still under way as of December 31",
      [s["title"] for s in later["going"]] == ["Ongoing Show"])
check("...rather than abandoned because it is March now",
      not any(s["title"] == "Ongoing Show" for s in later["also"]))

print("\nwhen a year gets a page")
check("not before December", review.review_years(date(2026, 11, 30)) == [])
check("from December 1", review.review_years(date(2026, 12, 1)) == [2026])
check("a finished year keeps its page", review.review_years(date(2027, 3, 1)) == [2026])
check("and the next one joins it in its own December",
      review.review_years(date(2027, 12, 2)) == [2026, 2027])

print("\nwriting and publishing")
real_years = review.review_years
review.review_years = lambda today=None: [2026]
render.write_output()
page = render.review_path(2026)
check("the year's page is written to a folder of its own",
      page.exists() and page.parent.name == "2026" and page.name == "index.html")
check("the log links to it", 'href="2026/"' in config.OUT_PATH.read_text())

sent = []


class _Done:
    returncode, stderr = 0, ""


real_run = publish.subprocess.run
publish.subprocess.run = lambda command, **kw: sent.append(command) or _Done()
real_host, real_user = config.NFSN_SSH_HOST, config.NFSN_SSH_USER
config.NFSN_SSH_HOST, config.NFSN_SSH_USER = "example.invalid", "nobody"
real_meta = db.set_meta
db.set_meta = lambda *a, **kw: None
try:
    publish.push()
finally:
    publish.subprocess.run = real_run
    config.NFSN_SSH_HOST, config.NFSN_SSH_USER = real_host, real_user
    db.set_meta = real_meta
folder = [c for c in sent if c[-2] == str(page.parent)]
check("the publish sends the year's folder, so the host creates it",
      len(folder) == 1 and folder[0][-1].endswith("/"))

review.review_years = lambda today=None: []
render.write_output()
check("with no year page yet, the log has no link to one",
      '<a class="review-link"' not in config.OUT_PATH.read_text())
review.review_years = real_years

print(f"\n{'ALL PASS' if not failures else str(len(failures)) + ' FAILED: ' + ', '.join(failures)}")
sys.exit(1 if failures else 0)
