"""The year in review: what one year of the log adds up to.

A second page beside the log, one per year, built from the same events and the
same season arithmetic as the feed (stats.py). Everything on it is counted
rather than judged, with one exception the log already makes: the standouts.

It deliberately leaves out stats' "abandoned". That label is right about most
seasons and wrong about exactly the ones a public page cannot afford: a season
TMDb has no length for reads as walked out on whatever happened, and so does
one watched mostly where no sensor could see -- in 2026 that put a season with
a standout in it on the abandoned list. Being told in public that you gave up
on something you finished is the one error this page could make that would
actually offend, so those seasons are listed under "also watched" with no
verdict at all.

A finished year is shown as it stood on December 31: events after it are not
counted, and the seasons' status is worked out as of that day, so the page
stops changing when the year does.
"""
from collections import Counter, defaultdict
from datetime import date, datetime

from . import config, db, stats
from .grouping import curly_apostrophes, night_of, normalize

STILL_GOING = ("watching", "waiting", "paused")


def review_years(today=None):
    """The years with a page: each finished one, and this one in its last month."""
    today = today or date.today()
    last = today.year if today.month >= config.REVIEW_OPENS_MONTH else today.year - 1
    return list(range(config.REVIEW_FIRST_YEAR, last + 1))


def _local(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()


def _count(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def _month(d, year):
    """'June', or 'December 2025' when it is not the year under review."""
    return d.strftime("%B") if d.year == year else f"{d.strftime('%B')} {d.year}"


def _day(d, year):
    return f"{_month(d, year)} {d.day}"


def _months(first, last, year):
    a, b = _month(first, year), _month(last, year)
    return a if a == b else f"{a} to {b}"


def _days(first, last, year):
    if first == last:
        return _day(first, year)
    if (first.year, first.month) == (last.year, last.month):
        return f"{_month(first, year)} {first.day}\u2013{last.day}"
    return f"{_day(first, year)} \u2013 {_day(last, year)}"


def _finished_line(season, year):
    """How a finished season went, in a clause: the pace without the label."""
    first, last = season["first_day"], season["last_day"]
    episodes = _count(season["episodes_watched"], "episode")
    if season["pace"] == "weekly":
        line = f"{episodes}, {_months(first, last, year)}"
        # The tell from miniPRD 22: a largest gap inside the weekly band means
        # keeping up with every release, not catching up later.
        if (season["max_gap_days"] is not None
                and season["max_gap_days"] <= config.WEEKLY_GAP_DAYS[1]):
            line += " \u00b7 never missed a week"
        return line
    if season["pace"] == "sporadic":
        return f"{episodes}, {_months(first, last, year)}"
    nights = "one night" if season["nights"] == 1 else f"{season['nights']} nights"
    return f"{episodes} in {nights}, {_days(first, last, year)}"


def _season_label(season):
    return f"S{season['season']}" if season["season"] is not None else None


def _longest_run(nights):
    """(length, first night, last night) of the longest stretch of nights in a row."""
    best = (1, nights[0], nights[0]) if nights else (0, None, None)
    start = previous = nights[0] if nights else None
    for night in nights[1:]:
        if (night - previous).days != 1:
            start = night
        previous = night
        length = (night - start).days + 1
        if length > best[0]:
            best = (length, start, night)
    return best


def year_review(year, events=None, today=None):
    """Everything the year's page prints, as plain data."""
    rows = events if events is not None else db.visible_events()
    today = today or date.today()
    year_end = date(year, 12, 31)
    as_of = min(today, year_end)

    in_year = [r for r in rows if _local(r["watched_at"]).year == year]
    through = [r for r in rows if _local(r["watched_at"]).year <= year]
    episodes = [r for r in in_year if r["media_type"] == "episode"]
    films = sorted((r for r in in_year if r["media_type"] == "movie"),
                   key=lambda r: _local(r["watched_at"]))

    nights = sorted({night_of(r["watched_at"]) for r in in_year})

    # --- the shape of the year ---------------------------------------------
    per_month = Counter(_local(r["watched_at"]).month for r in in_year)
    peak = max(per_month.values(), default=0)
    busiest = next((m for m in range(1, 13) if peak and per_month[m] == peak), None)
    months = [{
        "name": date(year, m, 1).strftime("%B"),
        "initial": date(year, m, 1).strftime("%B")[0],
        "count": per_month[m],
        "share": per_month[m] / peak if peak else 0,
        "peak": m == busiest,
    } for m in range(1, 13)]

    sittings = Counter((normalize(r["title"]), night_of(r["watched_at"])) for r in episodes)
    biggest = None
    if sittings:
        (key, night), count = min(sittings.items(), key=lambda kv: (-kv[1], kv[0][1]))
        if count > 1:
            names = Counter(r["title"] for r in episodes if normalize(r["title"]) == key)
            biggest = {"count": count, "date": _day(night, year),
                       "title": curly_apostrophes(names.most_common(1)[0][0])}

    run_length, run_first, run_last = _longest_run(nights)
    run = ({"length": run_length, "dates": _days(run_first, run_last, year)}
           if run_length > 1 else None)

    # --- seasons --------------------------------------------------------------
    seasons = [s for s in stats.show_seasons(events=through, today=as_of)
               if datetime.fromisoformat(s["last"]).date() >= date(year, 1, 1)]
    # The dates a season ran between, as the log prints them: the local
    # calendar day of each play. stats' first and last are night_of() nights,
    # whose 11pm cut in winter put a season finished at 11:57pm one day later
    # here than on the log.
    days = defaultdict(list)
    for r in through:
        if r["media_type"] == "episode":
            days[(normalize(r["title"]), r["season"])].append(_local(r["watched_at"]).date())
    for s in seasons:
        s["label"] = _season_label(s)
        played = days[(normalize(s["title"]), s["season"])]
        s["first_day"], s["last_day"] = min(played), max(played)
    finished = sorted((s for s in seasons if s["status"] == "finished"),
                      key=lambda s: s["last"])
    for s in finished:
        s["line"] = _finished_line(s, year)
    groups = [
        ("Devoured", [s for s in finished if s["pace"] in ("devoured", "single")]),
        ("Week by week", [s for s in finished if s["pace"] == "weekly"]),
        ("On and off", [s for s in finished if s["pace"] == "sporadic"]),
    ]

    # Only where the season's length is known: "4 of 10" is a fact, and a
    # season with no length says nothing about how far along it is.
    going = sorted((s for s in seasons
                    if s["status"] in STILL_GOING and s["episodes_in_season"]
                    and s["season"] is not None),
                   key=lambda s: s["last"], reverse=True)
    for s in going:
        s["line"] = f"{s['episodes_watched']} of {s['episodes_in_season']}" + (
            " \u00b7 still airing" if s["still_airing"] else "")

    listed = {id(s) for s in finished} | {id(s) for s in going}
    # An Apple TV night not yet given its season number forms a season of its
    # own, None. Beside a numbered season of the same show it is a duplicate.
    numbered = {normalize(s["title"]) for s in seasons if s["season"] is not None}
    also = sorted((s for s in seasons if id(s) not in listed
                   and not (s["season"] is None and normalize(s["title"]) in numbered)),
                  key=lambda s: (normalize(s["title"]), s["season"] or 0))
    for s in also:
        s["line"] = _count(s["episodes_watched"], "episode")

    # --- the rest ---------------------------------------------------------------
    standouts = []
    for r in sorted((r for r in in_year if r["standout"]),
                    key=lambda r: _local(r["watched_at"])):
        detail = None
        if r["media_type"] == "episode" and r["season"] is not None and r["episode"] is not None:
            detail = f"S{r['season']} E{r['episode']}"
        standouts.append({
            "title": curly_apostrophes(r["title"]),
            "detail": detail,
            "episode_title": curly_apostrophes(r["episode_title"]),
            "note": curly_apostrophes(r["standout_note"]) or None,
            "imdb_id": r["imdb_id"],
            "date": _day(_local(r["watched_at"]).date(), year),
        })

    film_rows = [{
        "title": curly_apostrophes(r["title"]),
        "year": r["year"],
        "imdb_id": r["imdb_id"],
        "date": f"{_local(r['watched_at']).strftime('%b')} {_local(r['watched_at']).day}",
        "standout": bool(r["standout"]),
    } for r in films]

    # The Apple TV listener started partway through the log's first year. Say
    # so, or that year reads as though nothing was watched anywhere else.
    first_apple_tv = min((_local(r["watched_at"]).date() for r in rows
                          if r["source"] == "appletv"), default=None)
    apple_tv_from = (first_apple_tv.strftime("%B")
                     if first_apple_tv and first_apple_tv.year == year
                     and first_apple_tv > date(year, 1, 1) else None)

    return {
        "year": year,
        "complete": today > year_end,
        "through": _day(as_of, year),
        "apple_tv_from": apple_tv_from,
        "episodes": len(episodes),
        "shows": len({normalize(r["title"]) for r in episodes}),
        "films": len(film_rows),
        "nights": len(nights),
        "days": (as_of - date(year, 1, 1)).days + 1,
        "months": months,
        "busiest": months[busiest - 1] if busiest else None,
        "biggest_night": biggest,
        "run": run,
        "standouts": standouts,
        "finished": finished,
        "groups": [(name, items) for name, items in groups if items],
        "going": going,
        "film_list": film_rows,
        "also": also,
    }
