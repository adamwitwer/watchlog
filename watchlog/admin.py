"""The delete surface.

Deliberately small and deliberately private: it answers the LAN and the
Tailnet, never the internet (lan.py enforces that per request), and is the only
interaction Watchlog asks for.

Deleting hides rather than destroys, so a mistaken delete can be undone. An
entry on the page may be several events -- a night of episodes -- so deleting
one hides the whole group.

It also accepts season, episode and episode title by hand, because the Apple TV
reports none of them: the device gives a series name and nothing else. Typing is
the only way those entries get to parity with the Plex ones, and it is offered
only for entries backed by a single event, which every Apple TV entry is. The
numbers are the part only he knows; an episode title left blank is looked up.

And it accepts whole entries by hand, for the platforms no sensor reaches --
Netflix above all, which reports nothing at all from the Apple TV. This is a
departure from "logged automatically", but not from the rule that mattered:
nothing stands between watching and publishing, and an entry typed after the
fact adds no confirmation step to the automatic path.
"""
import hmac
import logging
import re
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from flask import (Flask, make_response, redirect, render_template,
                   request, url_for)

from . import config, db, enrich, lan, publish, render
from .grouping import group, local_night_of, night_of, normalize

log = logging.getLogger("watchlog.admin")
app = Flask(__name__, template_folder=str(config.ROOT / "templates"))
# The forms are a few lines of text. Anything near this size is not one of them.
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
lan.restrict(app)

COOKIE = "watchlog_admin"


def _authorised():
    supplied = request.cookies.get(COOKIE) or request.args.get("token", "")
    return bool(config.ADMIN_TOKEN) and hmac.compare_digest(
        supplied, config.ADMIN_TOKEN
    )


def _date_label(iso):
    moment = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    return f"{moment.strftime('%b')} {moment.day}, {moment.year}"


def _ago(iso):
    """'12 minutes ago', roughly. Precision past the useful point is noise."""
    delta = datetime.now(timezone.utc) - datetime.fromisoformat(iso)
    seconds = max(0, int(delta.total_seconds()))
    if seconds < 90:
        return "just now"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minutes ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    return f"{hours // 24} days ago"


def _at(iso):
    return datetime.fromisoformat(iso)


def _beat(label, key, stale_after_seconds, cadence, error_key=None,
          error_at_key=None):
    """One line of 'is this thing actually running'.

    There are two ways to be broken and they are not the same thing. A
    heartbeat that has stopped being refreshed means wedged -- that is the age
    check, and it only applies to something with a cadence to miss. An attempt
    that raised means failing, whatever the age. Age alone was not enough:
    reconcile could error at 10:00, still be holding a 09:00 success, and read
    green for another hour.

    Pass stale_after_seconds=None for something that runs only when there is
    something to do, where a long silence is not evidence of anything.
    """
    ok_at = db.get_meta(key)
    error = (db.get_meta(error_key) if error_key else None) or None
    error_at = db.get_meta(error_at_key) if error_at_key else None

    failed = bool(error and error_at
                  and (not ok_at or _at(error_at) > _at(ok_at)))
    stale = bool(
        stale_after_seconds and ok_at
        and (datetime.now(timezone.utc) - _at(ok_at)).total_seconds()
        > stale_after_seconds
    )
    broken = failed or stale

    if not ok_at and not failed:
        return {"label": label, "state": "unknown",
                "text": f"{label} has not reported yet.",
                "error": None, "error_ago": None}

    if failed:
        # Both can be true at once. Which run failed is the more useful
        # headline; that it has also stopped keeping up is worth the extra
        # clause rather than a second line.
        text = f"{label} failed {_ago(error_at)}"
        if stale:
            text += f" — {cadence}, so something is wrong"
    elif stale:
        text = f"{label} {_ago(ok_at)} — {cadence}, so something is wrong"
    else:
        text = f"{label} {_ago(ok_at)}"

    return {
        "label": label,
        "state": "stale" if broken else "ok",
        "text": text,
        # Only worth showing while it is still the current story.
        "error": error if broken else None,
        "error_ago": _ago(error_at) if (broken and error and error_at) else None,
    }


def _webhook_beat():
    """The Plex webhook, measured by what reconcile has had to clean up after.

    Age proves nothing here: a week without a delivery is a week of not
    watching anything on Plex. And since reconcile backfills whatever the
    webhook drops, a dead webhook now has no visible consequence either --
    which is worse than the original bug, because the log stays correct while
    the live sensor rots.

    What does prove something is reconcile finding plays at all. Every row it
    recovers is one the webhook should have delivered and didn't, so a recovery
    more recent than the last live delivery means the webhook is not working
    now. A delivery after the last recovery means it came back.
    """
    label = "Plex webhook"
    ok_at = db.get_meta(config.META_WEBHOOK_OK)
    missed_at = db.get_meta(config.META_WEBHOOK_MISSED_AT)
    missed = db.get_meta(config.META_WEBHOOK_MISSED)

    if not ok_at and not missed_at:
        return {"label": label, "state": "unknown",
                "text": f"{label} has not delivered yet.",
                "error": None, "error_ago": None}

    if missed_at and (not ok_at or _at(missed_at) > _at(ok_at)):
        plays = f"{missed} play{'' if missed == '1' else 's'}" if missed else "plays"
        return {
            "label": label, "state": "stale",
            "text": f"{label} — reconcile recovered {plays} {_ago(missed_at)} "
                    f"that it should have delivered",
            "error": (f"Last live delivery {_ago(ok_at)}." if ok_at
                      else "It has never delivered."),
            "error_ago": None,
        }

    return {"label": label, "state": "ok",
            "text": f"{label} delivered {_ago(ok_at)}",
            "error": None, "error_ago": None}


def _code_changed_at():
    """When the code the services are running was last edited.

    Only `.py` files. Jinja reloads templates on change by itself, which is
    part of why a stale process is easy to miss: edit the template and the page
    updates, edit grouping.py and it does not.
    """
    newest = max((path.stat().st_mtime
                  for path in (config.ROOT / "watchlog").glob("*.py")),
                 default=0)
    return datetime.fromtimestamp(newest, timezone.utc)


def _code_beat():
    """Whether anything is still running code from before the last change.

    The question the other lines cannot ask. Every one of them reports on
    whether a thing is *running*, and a service running three-week-old code is
    running perfectly -- it publishes, it answers, it records its heartbeat. It
    just quietly undoes whatever changed in between, which is how the curly
    apostrophes came back straight the same evening they went out.
    """
    changed = _code_changed_at()
    stale, silent = [], []
    for unit, key in config.META_STARTED.items():
        started = db.get_meta(key)
        if not started:
            silent.append(unit)
        elif _at(started) < changed:
            stale.append(unit)

    if stale:
        names = ", ".join(sorted(stale))
        return {"label": "Running code", "state": "stale",
                "text": f"{names} started before the code last changed"
                        f" — restart {'it' if len(stale) == 1 else 'them'}",
                "error": None, "error_ago": None}
    if silent:
        return {"label": "Running code", "state": "unknown",
                "text": f"{', '.join(sorted(silent))} has not said when it started.",
                "error": None, "error_ago": None}
    return {"label": "Running code", "state": "ok",
            "text": "Every service is running the current code",
            "error": None, "error_ago": None}


def _health():
    """The chain: both sensors, both safety nets, the way out, the way back."""
    return [
        _webhook_beat(),
        _beat("Apple TV listener polled", config.META_APPLETV_OK,
              config.APPLETV_STALE_AFTER_MINUTES * 60, "it polls constantly"),
        _beat("Last reconcile", config.META_RECONCILE_OK,
              config.RECONCILE_STALE_AFTER_HOURS * 3600, "it runs hourly",
              config.META_RECONCILE_ERROR, config.META_RECONCILE_ERROR_AT),
        # Given twice the cadence before it counts as late: it rides on the
        # reconcile timer, so one skipped hour would otherwise show up here as
        # a second alarm saying the same thing.
        _beat("Last library sweep", config.META_SWEEP_OK,
              config.SWEEP_EVERY_HOURS * 2 * 3600, "it runs daily"),
        # No cadence: publishing happens when something changes, so a quiet
        # week is not a fault. Only a failed attempt is.
        _beat("Last publish", config.META_PUBLISH_OK, None, None,
              config.META_PUBLISH_ERROR, config.META_PUBLISH_ERROR_AT),
        # Last, because it is the only line here about the day everything else
        # is gone. Given twice its cadence before it counts as late.
        _beat("Last backup", config.META_BACKUP_OK,
              config.BACKUP_STALE_AFTER_HOURS * 3600, "it runs nightly",
              config.META_BACKUP_ERROR, config.META_BACKUP_ERROR_AT),
        # Not about whether something is running, but about *what* it is
        # running -- the one way everything above can be green and still wrong.
        _code_beat(),
    ]


def _decorate(entries, by_id=None):
    for entry in entries:
        entry["date_label"] = _date_label(entry["watched_at"])
        entry["id_list"] = ",".join(str(i) for i in entry["ids"])
        # Editing writes to one row, so it is offered only where the entry is
        # one row. A multi-episode night has no single season/episode to set.
        entry["editable"] = None
        entry["editable_date"] = None
        if by_id and len(entry["ids"]) == 1 and entry["media_type"] == "episode":
            entry["editable"] = by_id.get(entry["ids"][0])
            if entry["editable"]:
                # The local date, because that is the one the page prints and
                # therefore the one anyone would be correcting.
                entry["editable_date"] = datetime.fromisoformat(
                    entry["editable"]["watched_at"].replace("Z", "+00:00")
                ).astimezone().date().isoformat()
        # Every event behind the entry, so a standout can be pinned to the one
        # episode it was rather than to the whole night.
        entry["episodes"] = [by_id[i] for i in entry["ids"]
                             if by_id and i in by_id]
    return entries


def _next_episode(event_id):
    """The add form, filled in with the episode after this show's latest.

    For a series no sensor can see -- Netflix, mostly -- where the entries come
    one after another and each one used to mean typing the same show, service
    and season again. It pre-fills rather than adds: one click on an old entry
    by mistake should cost nothing, and the Add button is already the place
    duplicates get refused.

    "Latest" is the highest season and episode logged for the show, not the
    entry that was clicked, so the link works from any entry. When TMDb says
    the season is over, the next episode is the first of the season after.
    """
    with db.connect() as conn:
        start = conn.execute(
            "SELECT title, media_type FROM events WHERE id = ?", (event_id,)
        ).fetchone()
        if not start or start["media_type"] != "episode":
            return None
        key = normalize(start["title"])
        rows = [r for r in conn.execute(
                    "SELECT * FROM events WHERE media_type = 'episode' AND hidden = 0")
                if normalize(r["title"]) == key]
    if not rows:
        return None

    numbered = [r for r in rows if r["season"] is not None and r["episode"] is not None]
    newest = max(rows, key=lambda r: r["watched_at"])
    latest = max(numbered, key=lambda r: (r["season"], r["episode"])) if numbered else None

    titles = [r["title"] for r in rows]
    imdb_ids = [r["imdb_id"] for r in rows if r["imdb_id"]]
    imdb_id = max(set(imdb_ids), key=imdb_ids.count) if imdb_ids else None

    season = episode = None
    if latest:
        season, episode = latest["season"], latest["episode"] + 1
        length = db.season_lengths().get((imdb_id, latest["season"])) if imdb_id else None
        if length and latest["episode"] >= length:
            season, episode = latest["season"] + 1, 1

    return {
        "title": max(set(titles), key=titles.count),
        "service": newest["service"],
        "year": next((r["year"] for r in sorted(rows, key=lambda r: r["watched_at"],
                                                  reverse=True) if r["year"]), None),
        "season": season,
        "episode": episode,
        "episode_title": (enrich.episode_name(imdb_id, season, episode)
                          if imdb_id and episode else None),
    }


@app.get("/")
def index():
    if not _authorised():
        return "Not found", 404

    requested = request.args.get("next", "")
    prefill = _next_episode(int(requested)) if requested.isdigit() else None

    rows = db.recent_events(limit=400)
    by_id = {r["id"]: r for r in rows}
    visible = _decorate(group([r for r in rows if not r["hidden"]]), by_id)
    hidden = _decorate(group([r for r in rows if r["hidden"]]))

    response = make_response(
        render_template("admin.html.j2", visible=visible, hidden=hidden,
                        published=config.PAGE_LIMIT,
                        services=config.MANUAL_SERVICES,
                        health=_health(),
                        today=datetime.now().astimezone().date().isoformat(),
                        prefill=prefill,
                        error=request.args.get("error"),
                        notice=request.args.get("notice"))
    )
    # Accept the token once in the URL, then keep it in a cookie so the page
    # can be bookmarked without the secret sitting in browser history.
    if request.args.get("token"):
        response.set_cookie(COOKIE, config.ADMIN_TOKEN, max_age=60 * 60 * 24 * 365,
                            httponly=True, samesite="Lax")
    return response


def _republish():
    try:
        render.write_output()
        publish.push()
    except Exception:
        log.exception("republish after change failed")


def _apply(hidden):
    ids = [int(i) for i in request.form.get("ids", "").split(",") if i.strip()]
    if not ids:
        return
    db.set_hidden(ids, hidden=hidden)
    log.info("%s %d event(s)", "hid" if hidden else "restored", len(ids))
    _republish()


@app.post("/hide")
def hide():
    if not _authorised():
        return "Not found", 404
    _apply(True)
    return redirect(url_for("index"))


@app.post("/restore")
def restore():
    if not _authorised():
        return "Not found", 404
    _apply(False)
    return redirect(url_for("index"))


class _BadField(Exception):
    pass


def _optional_int(name):
    """A whole number, or None for a field left blank."""
    raw = (request.form.get(name) or "").strip()
    if not raw:
        return None
    if not raw.isdigit():
        raise _BadField(f"{name} must be a whole number")
    return int(raw)


def _moved_to(existing_iso, date_text):
    """The same moment on a different day, or None to leave it where it is.

    The clock time is kept and only the calendar date moves. A play recorded at
    22:52 was an evening, and dropping it to midnight or to a fixed hour would
    push it across the 4am rollover and file it under the wrong night. The date
    typed in is the *local* one, because that is the date the page prints.
    """
    if not date_text:
        return None
    try:
        chosen = datetime.strptime(date_text.strip(), "%Y-%m-%d").date()
    except (ValueError, AttributeError):
        raise _BadField("date must be a real date")
    was = datetime.fromisoformat(existing_iso.replace("Z", "+00:00")).astimezone()
    if was.date() == chosen:
        return None
    return was.replace(year=chosen.year, month=chosen.month,
                       day=chosen.day).astimezone(timezone.utc).isoformat()


def _show_imdb_id(title):
    """The IMDb id the log holds for a series: the one most of its rows carry."""
    key = normalize(title)
    with db.connect() as conn:
        ids = [r["imdb_id"] for r in conn.execute(
                   "SELECT title, imdb_id FROM events "
                   "WHERE media_type = 'episode' AND imdb_id IS NOT NULL")
               if normalize(r["title"]) == key]
    return max(set(ids), key=ids.count) if ids else None


def _episode_title_from_tmdb(title, season, episode):
    """The title of an episode saved with its numbers but not its name, or None.

    The Apple TV reports neither, so every one of its entries used to mean
    typing both. The numbers are the part only he knows; once they are in, the
    name is TMDb's to supply, the way the next-episode link already supplies it.

    Only ever asked for when the title field is blank, so anything typed wins,
    and a wrong guess is corrected by typing over it. Clearing the field asks
    again. The id comes from any row of the show rather than this one, so a
    show the enricher resolved once is enough. Every failure is None and the
    field stays empty, as it would have before.
    """
    if season is None or episode is None:
        return None
    imdb_id = _show_imdb_id(title)
    return enrich.episode_name(imdb_id, season, episode) if imdb_id else None


@app.post("/edit")
def edit():
    if not _authorised():
        return "Not found", 404

    try:
        event_id = int(request.form.get("id", ""))
        season = _optional_int("season")
        episode = _optional_int("episode")
        with db.connect() as conn:
            row = conn.execute("SELECT title, watched_at FROM events WHERE id = ?",
                               (event_id,)).fetchone()
        if not row:
            raise _BadField("no such entry")
        watched_at = _moved_to(row["watched_at"], request.form.get("date"))
    except (ValueError, _BadField) as exc:
        # Say so rather than silently discarding what was typed.
        log.warning("rejected edit: %s", exc)
        return redirect(url_for("index", error=str(exc)))

    episode_title = (request.form.get("episode_title") or "").strip()[:200] or None
    if episode_title is None:
        episode_title = _episode_title_from_tmdb(row["title"], season, episode)
    db.update_details(event_id, season, episode, episode_title, watched_at)
    if season is not None and episode is not None:
        # An Apple TV row has no numbers until now, so the lead-in check that
        # runs when a row is written could not judge it then. Each episode of an
        # evening is its own row since miniPRD 40, so a rewatched ending before
        # the next episode arrives as one, and this is when it can be told.
        with db.connect() as conn:
            db.hide_lead_ins(conn, row["title"], watched_at or row["watched_at"])
    log.info("edited event %s: S%s E%s %r%s", event_id, season, episode,
             episode_title, f" moved to {watched_at[:10]}" if watched_at else "")
    _republish()
    return redirect(url_for("index"))


@app.post("/standout")
def standout():
    """Mark one episode or film as a standout, or take it back.

    Deliberately one bit and deliberately rare -- about one episode in a good
    season. A five-point scale would demand a verdict on every entry and get a
    shrug for most of them; this is the only thing in the log that is a
    judgement rather than something a sensor observed, so it is worth keeping
    scarce enough to mean something.
    """
    if not _authorised():
        return "Not found", 404

    try:
        event_id = int(request.form.get("id", ""))
    except ValueError:
        return redirect(url_for("index", error="which entry?"))

    on = request.form.get("on") == "1"
    # The field is always on the form, so "" means "cleared" rather than
    # "unspecified" -- but un-marking posts whatever is in the box, which keeps
    # the writing through a mis-click.
    note = request.form.get("note")
    db.set_standout(event_id, on, note)
    log.info("%s event %s as a standout%s", "marked" if on else "unmarked",
             event_id, " with a note" if (note or "").strip() else "")
    _republish()
    return redirect(url_for("index"))


@app.post("/rename")
def rename():
    """Fix a show or film title.

    The one field on an entry that had no way to be corrected. Sources spell
    the same show differently and typing it by hand invites typos; either way
    the result is one show appearing twice -- twice on the page, and split in
    half by anything that counts episodes.

    Scoped by media_type, not just the normalised key. "Furious" is a 2026
    series and "The Furious" a 2026 film; normalize() strips the leading
    article that tells them apart, so a key-only rename would quietly rename
    the film too.
    """
    if not _authorised():
        return "Not found", 404

    try:
        old_title = (request.form.get("title") or "").strip()
        new_title = (request.form.get("new_title") or "").strip()[:200]
        media_type = request.form.get("media_type") or ""
        if not old_title or not new_title:
            raise _BadField("a title is required")
        if new_title == old_title:
            raise _BadField("that is already the title")
    except _BadField as exc:
        log.warning("rejected rename: %s", exc)
        return redirect(url_for("index", error=str(exc)))

    # Every spelling that shares the normalised key, within this media type --
    # so "INVINCIBLE (2021)" and "Invincible (2021)" are fixed together, which
    # is the whole point of doing this from one entry rather than each.
    key = normalize(old_title)
    titles = [t for t, kind in db.titled_events(media_type)
              if normalize(t) == key]
    changed = db.rename_title(titles, new_title)

    # The enricher caches on the normalised title. If the rename changed that
    # key, the old row now describes a spelling nothing uses.
    if normalize(new_title) != key:
        db.forget_title(key)

    log.info("renamed %r -> %r across %d spelling(s), %d event(s)",
             old_title, new_title, len(titles), changed)
    _republish()
    return redirect(url_for(
        "index",
        notice=f"Renamed to {new_title} — {changed} "
               f"entr{'y' if changed == 1 else 'ies'} updated.",
    ))


# tt plus seven digits, or eight for anything numbered since about 2020.
IMDB_ID = re.compile(r"^tt\d{7,8}$")


@app.post("/match")
def match():
    """Correct what a title resolved to.

    TMDb search is taken in popularity order and is usually right, but "Dark
    Matter" is a 2024 Apple TV+ series and a 2015 Syfy one, and when it picks
    wrong the result is a wrong IMDb link on a public page with no way to fix
    it. This is that way.

    The correction is against the title, not the entry: one show resolves once
    and every entry for it carries the answer, so fixing it from any one of
    them fixes all of them.
    """
    if not _authorised():
        return "Not found", 404

    try:
        title = (request.form.get("title") or "").strip()
        if not title:
            raise _BadField("which title?")
        imdb = (request.form.get("imdb_id") or "").strip().lower() or None
        if imdb and not IMDB_ID.match(imdb):
            raise _BadField("an IMDb id looks like tt0903747")
        year = _optional_int("year")
    except _BadField as exc:
        log.warning("rejected match fix: %s", exc)
        return redirect(url_for("index", error=str(exc)))

    key = normalize(title)
    # Sources spell the same show differently often enough to matter, and the
    # enricher's cache is keyed on the normalised form -- so correct every
    # spelling that shares the key, not just the one that was clicked.
    titles = [t for t in db.event_titles() if normalize(t) == key]

    # tmdb_id is dropped rather than kept: it was resolved alongside the IMDb
    # id that just turned out to be wrong, so it points at the same wrong show.
    db.set_title_match(key, imdb, None, year)
    changed = db.update_identity(titles, imdb, None, year)

    log.info("match for %r pinned to %s (%s), %d event(s) updated",
             title, imdb or "nothing", year, changed)
    _republish()
    return redirect(url_for(
        "index",
        notice=f"{title} now points at {imdb or 'no IMDb entry'}"
               f" — {changed} entr{'y' if changed == 1 else 'ies'} updated.",
    ))


# Manual entries are anchored at 9pm local on the chosen date. Any evening hour
# would do; what matters is landing unambiguously inside that date's night, clear
# of both midnight and the 4am rollover, so the entry files under the day typed in.
# An episode of a show already logged that evening goes beside it instead:
# _beside_that_evening() below.
MANUAL_HOUR = 21


def _watched_at(date_text):
    """A chosen calendar date -> the UTC timestamp of that night."""
    try:
        day = datetime.strptime(date_text.strip(), "%Y-%m-%d").date()
    except (ValueError, AttributeError):
        raise _BadField("date must be a real date")
    local = datetime.combine(day, time(MANUAL_HOUR)).astimezone()
    return local.astimezone(timezone.utc).isoformat()


# How far from that evening's entry a hand-added episode is put: enough to sort
# before or after it, too little to claim anything about when it was watched,
# which the 9pm anchor never did either.
BESIDE = timedelta(minutes=1)


def _moment(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def _beside_that_evening(title, anchor, season, episode):
    """Where a hand-added episode goes when the show already has one that evening.

    The Apple TV records one row per show per evening, so a second episode the
    same night is typed in, and the device's row carries the time it really
    finished. When that was 11:30pm, it was past night_of()'s cut, which is
    11pm local in winter: the typed episode at 9pm and the device's row landed
    in different groups, and the page printed the evening as two lines with the
    later episode on top (miniPRD 38).

    So it goes a minute before that evening's first entry of the show when its
    number is lower than every numbered one there, and a minute after the last
    otherwise. Either way it joins their group, which orders episodes by number.
    If a minute would cross the cut, it takes the neighbour's time exactly.

    With no entry of the show that evening, 9pm stands, unless 9pm shares a
    group with the show's late finish the evening before. In winter the cut
    puts 11:30pm Sunday and 9pm Monday in one group, and the page printed a
    Sunday and a Monday as a single line (miniPRD 40). Then the episode goes
    to 11:30pm, or 12:30am, whichever groups apart from every other evening.
    """
    key = normalize(title)
    evening = local_night_of(anchor)
    with db.connect() as conn:
        show = [r for r in conn.execute(
                    "SELECT title, watched_at, season, episode FROM events "
                    "WHERE media_type = 'episode' AND hidden = 0")
                if normalize(r["title"]) == key]
    same = sorted((r for r in show if local_night_of(r["watched_at"]) == evening),
                  key=lambda r: _moment(r["watched_at"]))
    if not same:
        others = {night_of(r["watched_at"]) for r in show}
        day = _moment(anchor).astimezone().date()
        for moment in (_moment(anchor),
                       datetime.combine(day, time(23, 30)).astimezone(),
                       datetime.combine(day + timedelta(days=1), time(0, 30)).astimezone()):
            placed = moment.astimezone(timezone.utc).isoformat()
            if night_of(placed) not in others:
                return placed
        return anchor

    numbered = [(r["season"], r["episode"]) for r in same
                if r["season"] is not None and r["episode"] is not None]
    earlier = (season is not None and episode is not None and bool(numbered)
               and all((season, episode) < n for n in numbered))
    neighbour = same[0]["watched_at"] if earlier else same[-1]["watched_at"]
    placed = (_moment(neighbour) + (-BESIDE if earlier else BESIDE)
              ).astimezone(timezone.utc).isoformat()
    return placed if night_of(placed) == night_of(neighbour) else neighbour


@app.post("/add")
def add():
    if not _authorised():
        return "Not found", 404

    try:
        title = (request.form.get("title") or "").strip()[:200]
        if not title:
            raise _BadField("a title is required")
        service = (request.form.get("service") or "").strip()[:40]
        if not service:
            raise _BadField("a service is required")

        watched_at = _watched_at(request.form.get("date"))
        kind = "movie" if request.form.get("media_type") == "movie" else "episode"
        season = _optional_int("season")
        episode = _optional_int("episode")
        year = _optional_int("year")
    except _BadField as exc:
        log.warning("rejected new entry: %s", exc)
        return redirect(url_for("index", error=str(exc)))

    episode_title = (request.form.get("episode_title") or "").strip()[:200] or None
    if kind == "movie":
        # Seasons and episode titles belong to episodes; drop them rather than
        # storing fields that would render as nonsense on a film.
        season = episode = None
        episode_title = None
    else:
        watched_at = _beside_that_evening(title, watched_at, season, episode)

    event = {
        "watched_at": watched_at,
        "source": "manual",
        "service": service,
        "media_type": kind,
        "title": title,
        "episode_title": episode_title,
        "year": year,
        "season": season,
        "episode": episode,
        "imdb_id": None,
        "tmdb_id": None,
        # The same shape the sensors write, so a hand-typed entry and a
        # scrobble for the same episode still recognise each other.
        "dedup_key": f"{normalize(title)}|{kind}|{season}|{episode}",
        "hidden": 0,
        "raw": None,
    }

    new_id = db.insert_event(event)
    if new_id is None:
        # Refusing silently would look like the form did nothing.
        log.info("duplicate manual entry ignored: %s", event["dedup_key"])
        return redirect(url_for(
            "index",
            error=f"{title} is already logged within "
                  f"{config.DEDUP_WINDOW_HOURS} hours of that date",
        ))

    log.info("added %s: %s (%s) on %s", kind, title, service, watched_at[:10])
    try:
        enrich.enrich_pending()
    except Exception:
        log.exception("enrichment failed; publishing anyway")
    # After enrichment, so a show new to the log has an IMDb id to look up by.
    if kind == "episode" and episode_title is None:
        found = _episode_title_from_tmdb(title, season, episode)
        if found:
            db.update_details(new_id, season, episode, found)
    _republish()
    return redirect(url_for("index", notice=f"Added {title}."))


def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    db.init()
    db.record_start("watchlog-admin")
    lan.serve(app, config.ADMIN_PORT)


if __name__ == "__main__":
    main()
