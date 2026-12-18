# Watchlog

A running list of what I watch, published automatically to
**[adamwitwer.com/watchlog](https://adamwitwer.com/watchlog)**.

Nothing stands between watching something and it appearing on the page — no confirmation
step, no queue to review. What the sensors can't see, I can type in afterwards. Anything
I'd rather not have up there, I delete.

Design and decisions: [`miniPRD.txt`](miniPRD.txt)

## How it works

Everything with moving parts runs on a Raspberry Pi. Sensors write watch events to one
SQLite database; the Pi renders a single self-contained HTML file and rsyncs it to the
web host. The only public surface is that flat file.

### Where entries come from

- **Plex** — Plex Pass fires a webhook at 90% watched. This is server-side, so it covers
  Plex on the TV, in a browser, and on a phone equally. Plex supplies IMDb ids directly,
  so those entries need no lookup.
- **Apple TV** — a `pyatv` listener holds a connection to the Apple TV 4K and reports the
  playing title, position, and *which app* is playing. Push updates fire only on state
  change, so position is polled as well. Apps are allowlisted, which is also what stops
  Plex-on-the-Apple-TV being counted twice. The listener names every app it skips in its
  own log, so `journalctl -u watchlog-appletv | grep "ignoring app"` is the list of real
  bundle ids to allowlist from.
  The device names the series, never the episode, so the listener tells an evening's
  episodes apart by how they played: each one it watches reach 90% is its own entry,
  unless it finishes within 15 minutes of the last or was already past 90% when the
  listener first saw it. Those are the same episode again. Entries arrive without numbers;
  typing one in on the admin page fills in the title.
- **By hand** — the admin page can create a whole entry for anything no sensor reaches.
  Netflix above all: it reports no metadata at all from the Apple TV, so it is typed or it
  is nothing. Manual entries are stored with `source = manual` and the same dedup key
  shape the sensors write, so a typed entry and a scrobble for the same episode recognise
  each other rather than both landing on the page.

### What happens to them

- **Grouping** — episodes collapse into one entry per show per night, with the day rolling
  over at `NIGHT_ROLLOVER_HOUR`. Six lines for one evening's bingeing would bury
  everything else on a page built around large type. Movies stay individual.
- **Typography** — straight apostrophes become curly ones on the way to the page and the
  feed. Sources disagree: Plex sends `Bob's`, while Apple's metadata and anything typed on
  a Mac send `Bob’s`, and the mixture reads as sloppiness on a page built around large
  type. Apostrophes only — directional quotation marks and dashes need to know what they
  are joining, and that is a parser with real failure modes. It happens at display time,
  so the database keeps what each source actually sent, and nothing downstream can notice:
  both marks are deleted by the search fold and stripped by `normalize()`, so search
  results and dedup keys are identical either way.
- **Enrichment** — TMDb resolves titles that arrive without ids into IMDb ids and years,
  cached per title. A `locked` flag pins a hand-corrected match so the enricher leaves it
  alone. The same module also learns how many episodes each watched season has, which is
  what lets the log tell finishing a show from giving up on one.
- **Publish** — Jinja2 renders the page and a JSON feed of the same entries; rsync over
  SSH puts both on NearlyFreeSpeech, alongside an `.htaccess` that stops the host's edge
  cache serving a stale copy for a quarter of an hour after every publish. `write_output()`
  writes both files, so neither can be forgotten by a caller.

### The page

Newest first, large type, no images. Each entry carries the title, the season and episode
where they're known, the episode title, the date, the service, and a link to IMDb.

- **Every entry is shown.** `PAGE_LIMIT` is `None`. The page is repetitive enough to
  compress about 9:1 — 240 entries are 179KB of HTML and 19KB over the wire — so there is
  little reason to cap it.
- **Episode titles** appear for nights of up to `EPISODE_TITLES_MAX` episodes. A longer
  binge keeps the episode range and drops the titles rather than turning one scannable
  line into a paragraph. The same episode twice in a night — a rewatch, or Plex scrobbling
  again — is named once, matching the range, which already collapses to `E7` not `E7, E7`. Plex's `Episode 4` placeholders are treated as absent, since they
  only restate the label above them.
- **A timeline rail** runs down the right edge, one hairline per entry, so a year of
  viewing reads as texture. Hovering expands a tick and labels it with its date; clicking
  jumps to that entry. On touch it becomes a labelled month index instead, since hover
  cannot reveal anything and a 4px tick is not a tap target. Past `RAIL_MAX_TICKS` the
  fine ticks thin out so the rail stays legible however long the log gets.
- **Standouts** — a small mark in the left margin beside the few entries worth remembering,
  with the word revealed on hover. Rare on purpose: roughly one episode in a good season.
  A five-point scale would demand a verdict on all 450 entries and collect a shrug for most
  of them; one bit, given sparingly, is the only thing in the log that is a *judgement*
  rather than something a sensor observed. Typing `standout` in the filter collects them.
  On a narrow screen there is no margin to hang it in, so it joins the line instead.
  A standout can carry a **note** — why it was the one — shown under the entry as an aside
  with the same accent rule down its left. It is the only prose on the page written by a
  person rather than assembled from a sensor, and it is searchable, so typing `sinestro`
  reaches the episode worth writing that down about. The note survives un-marking, because
  un-marking is one click and writing is not. It understands `**bold**` and `*italic*` —
  the only HTML this page accepts from a person, and the note is escaped *before* the
  asterisks are looked at, so nothing typed into the admin form can introduce a tag.
- **Month markers** — a heavier rule and a small label where one month becomes the next.
  The rail has always known where the boundaries are; the list itself said nothing, so
  scrolling a year of entries you had to read dates to find out. A rule rather than a
  heading, because the months are a texture to navigate by, not a hierarchy the entries
  belong to. Every entry carries its own `data-mlabel`, so when the filter hides the row
  that held the marker the script moves one class and the label follows.
- **Filtering** narrows the list as you type — `/` to focus, Escape to clear. Every entry
  is already in the page, so this is one substring test per row per keystroke: about
  0.2ms for the whole log, with no index and nothing to fetch. It matches the title, the
  season and episode label, the episode titles and the service, but not the year: on a
  page this full of numbers, typing `2019` to find one film would return everything
  released that year. While a filter is on, the rail rebuilds itself from the survivors,
  one tick per month, and disappears entirely when fewer than two months are left.

The one piece of JavaScript on the page is that filter and the month markers it keeps in
step, about 110 lines, inline. The search box ships `hidden` and the script reveals it, so
a browser without JavaScript is never shown an input that cannot do anything — and
everything else here, the rail included, is anchors and CSS that works regardless.

Each row carries a `data-q` attribute holding its searchable text, folded by
`render.search_normalize` — lowercased, diacritics stripped, apostrophes deleted so
`bobs` finds `Bob's`. The browser folds the typed query the same way. Those two folds
have to agree, so `tests/test_search.py` extracts the template's `fold()` and runs it
under node against the Python over the same corpus.

### The feed

The same log, as data, at
**[adamwitwer.com/watchlog/watchlog.json](https://adamwitwer.com/watchlog/watchlog.json)** —
published by the same rsync that publishes the page, so the two cannot drift apart.

It exists so something can *ask questions* of the log rather than read it: which shows in
Q1, how many films this year, when a series was last touched. The whole thing is one
document — 71KB, 10KB gzipped over the wire — so there is no paging and no query string.
A reader fetches it once and has everything.

The unit is the display entry, not the raw event: a night of five episodes is one thing
that happened, and it is what the page draws one line for. Each entry carries the local
`date` (the same one the page prints, so filtering a quarter needs no reasoning about time
zones), the raw `watched_at` beside it, `title`, `media_type`, `detail` (`S3 E4-E6`),
`season` and `episode_count` broken out so nothing has to parse that label back apart,
`episode_titles`, `year`, `service`, `imdb_id`, `standout` and `standout_note`. Films carry `null` for `season` and
`episode_count` — a film has no episodes, and saying `1` invites something downstream to
add them up. A night that crosses a season boundary carries `null` too, because there is
no single honest answer.

Alongside `entries` is a **`shows`** block: one record per show per season, carrying what
a reader cannot work out by eye — `pace`, `completion`, `status`, `median_gap_days`,
`max_gap_days`, `days_since`, and `standouts`, the count of episodes marked by hand. That arithmetic runs over every event, so it is done here
rather than estimated from a list.

The envelope has a `version`, so a reader can refuse a shape it does not understand rather
than answer from one it has misread.

Nothing new is exposed: the page has always shown every one of these fields to anyone who
looked. Hidden entries are excluded from both, because both are built from the same
`group(db.visible_events())`.

Above the title is a link back to **adamwitwer.com**, wearing the site's space invader —
the return trip for the homepage's own "See the log" card. The mark is the same inline SVG
the homepage uses in its footer, two frames swapped on hover so it marches, and it fills
with `currentColor` so it takes the accent along with the text. It is the first tab stop on
the page.

The icon in the tab is the site's own space invader, `/assets/si.png`. The page has to
name it explicitly: the root page's `<link>` uses a relative href, so nothing under
`/watchlog/` inherits it, and there is no `/favicon.ico` at the root to fall back to. The
href here is root-relative for the same reason — pointing at the shared file rather than
a copy, so the log follows if the site ever changes its icon.

### Ranking, without ratings

Nothing in the log is rated, and it still ranks shows — just not by episode count. Most of
what gets watched here is weekly-release television, so the count measures *how much has
aired*: nine shows sitting on exactly eight episodes is a release schedule, not a
preference.

`stats.py` measures the two things the schedule does not control.

**The gap between nights.** Coming back tomorrow is a choice; coming back in seven days is
the calendar. A short median gap is `devoured`; five to nine days is `weekly`. Within a
weekly show the *largest* gap is the interesting one — when it equals the cadence, no
episode was ever missed; when it is three times the cadence, the show was drifted away
from and caught up on later. Those look identical on a median.

**Whether the season was finished.** `enrich.refresh_seasons` asks TMDb how many episodes
each season actually has. Without that, "eight episodes then nothing" is unreadable: it is
a complete season of one show and a walkout halfway through another, and those are
opposite facts about the same number.

Which produces a `status` of `finished`, `watching`, `waiting`, `paused` or `abandoned`.
`waiting` earns its place: a season still airing has an episode count covering episodes
nobody could have watched yet, so being up to date and having given up look the same. TMDb
says which seasons are still running, and the log never accuses anyone of abandoning a
show they are waiting on.

The one thing here that is **not** inferred is the standout mark. Everything above reads
behaviour, and behaviour can lie: a show watched with someone else has a cadence set by two
diaries rather than by how good it was. A standout is the manual override for exactly that
blind spot, and the feed carries a per-season count so it can be ranked on.

None of it decides what a favourite *is*. It produces the evidence and leaves the ranking
to whoever asked, because the two cases above mean different things by the word and any
single score would quietly pick one.

The thresholds are all judgement calls rather than facts, so they live in `config.py`
where they can be argued with.

### The year in review

A page per year at `/watchlog/<year>/`, built by `review.py` from the same visible events
and the same season arithmetic as the feed. It is rewritten on every publish, like the log,
and the log links to it under its blurb. It opens in the year's last month
(`REVIEW_OPENS_MONTH`), so January 1 does not bring a review of nine days. 2025 has none,
because the log only reaches back to October of it (`REVIEW_FIRST_YEAR`).

It holds four numbers (episodes, shows, films, nights out of the days so far), the year by
month, the busiest month, the biggest single night and the longest run of nights in a
row. Then the standouts with their notes, the seasons finished (grouped as devoured, week
by week, or on and off, with "never missed a week" where the largest gap says so), the
seasons still going, the films in the order they were watched, and everything else under
"also watched".

**It never says abandoned.** stats' `abandoned` is right about most seasons and wrong about
the ones a public page cannot afford. A season TMDb has no length for reads as walked out
on, and so does one watched mostly where no sensor could see. In 2026 that put a season
with a standout in it on the abandoned list. Those seasons go under "also watched" with an
episode count and no verdict.

**A finished year stands still.** Events after December 31 are not counted, and the
seasons' status is worked out as of that day. A season quiet since mid-December is "carried
into" the next year rather than abandoned because it is March when someone looks.

The bars use the accent in light mode and one step deeper in dark. The dark accent is
tuned for text and hairlines and is too light for a filled mark there.

### The admin page

Private to the LAN and the Tailnet, 404s without its token, never exposed to the
internet. That last part is enforced, not just intended: `watchlog/lan.py` 404s any
request to the admin page or the webhook from an address outside the LAN or the
Tailnet, so a stray port forward or UPnP mapping exposes nothing. It can:

- **delete** an entry — hiding rather than destroying, so it can be restored, and
  republishing immediately
- **edit** the date, season, episode and episode title on any entry backed by a single
  event, which is every Apple TV entry, because the device reports none of them. Moving
  the date keeps the clock time: a play recorded late in the evening must not be dropped
  across the 4am rollover and filed under the wrong night. Leave the episode title blank
  and it is looked up from TMDb by the numbers; anything typed wins
- **add** an entry outright, resolving the IMDb link and year from the title, and the
  episode title too when it is left blank. A hand-added entry sits at 9pm on its date,
  unless the show already has an entry that evening: then it goes a minute before or after
  that one, by episode number, so the two share a line (miniPRD 38)
- **log the next episode** — every episode entry has a link that opens the add form already
  filled in: the show, the service it was last watched on, the episode after the highest
  one logged (rolling into the next season when TMDb says the last one is over), and that
  episode's title from TMDb. It fills the form rather than adding, so a stray click costs
  nothing and Add is still where duplicates get refused. Built for the series no sensor
  can see — Netflix, mostly — where each episode used to mean typing the same show again
- **mark a standout** — one episode, not the night: on an evening of two it is usually one
  of them that was the one, and saying which is the point. A toggle per episode, with a
  note field beside it; the note is kept even when the mark is taken back
- **fix a title** — a show spelled two ways is two shows to anything that counts them, and
  until this existed the title was the one field on an entry with no way to correct it.
  Renames every spelling that shares the normalised key, but only within the same media
  type: `Furious` is a 2026 series and `The Furious` a 2026 film, and `normalize()` strips
  the leading article that tells them apart
- **fix a bad match** — TMDb search takes the most popular result, which for an ambiguous
  title ("Dark Matter" is a 2024 Apple TV+ series and a 2015 Syfy one) is sometimes the
  wrong show, and the result is a wrong IMDb link on a public page. Typing the right id
  repoints every entry for that show — including other spellings that normalise to the
  same key — and pins it in the `titles` cache with `locked=1`, which is the first thing
  that has ever set the flag the schema always had. The stale `tmdb_id` is dropped rather
  than kept, since it was resolved alongside the id that turned out to be wrong.
- **report health** — see below

## Staying alive

Every component here has a healthy state that looks exactly like a dead one: they are all
silent when idle. Most of them have failed silently at least once.

- **The Plex webhook** stops without warning. PMS asks plex.tv for its hook list *once, at
  startup*; if that request loses a race with DNS after a reboot, it delivers to zero
  hooks until someone restarts it, and reports nothing.
- **`watchlog-reconcile.timer`** covers that by re-reading the last `RECONCILE_DAYS` of
  Plex's own history every hour and importing whatever is missing. Plex's history is the
  server's own record and is never wrong.
- **The Apple TV listener** can go deaf, and has done it two different ways — both from
  the half-open connection a reboot leaves behind, where the device has gone but the Pi was
  never told. The first time, `atv.metadata.playing()` awaited forever: eleven hours,
  nothing in the log. So the poll was bounded. The second time, after a power cut rebooted
  the Apple TV, `playing()` answered *instantly* — because pyatv serves it from a local
  cache and never touches the network. The bound had nothing to catch, and since the
  heartbeat was recorded on every poll, the admin page read green for fifty hours while
  the listener heard nothing. Now the heartbeat is earned only by a request the device has
  to answer itself — listing its apps, about 30ms — asked every five minutes, and on the
  very next tick after a miss. Three misses and the connection is rebuilt. The two failure
  counts are kept apart, so a cached poll succeeding can never cancel out a device that
  isn't replying. Each rebuild used to cost five minutes of deafness, because the wait
  before reconnecting never reset. Now it drops back to ten seconds after any session in
  which the device answered, and grows only while it can't be reached.
- **The Apple TV listener** has also heard a viewing and thrown it away. Its dedup key is
  the show and the night, and the night came from `night_of()`, whose 4am cutoff is UTC:
  11pm local in winter. A show finished at 11:27pm one evening and again at 9:50pm the
  next got the same key 22 hours apart, inside the 48-hour window, and the second was
  logged as `duplicate, ignored`. The key now uses `local_night_of()`. A dropped viewing
  shows up only in the listener's log, so check there first when a whole evening is missing.
  The same key also kept only the first episode of any evening: in December 2026 two of
  one season's ten were heard and thrown away as `duplicate, ignored`. Each finish now
  gets its own key (`show|appletv|evening|2` for the evening's second), and a repeat of the
  same episode is logged as `same episode again, ignored` instead.
- **Publishing** can fail on its own. Three of `push()`'s four callers catch the
  exception and carry on — only reconcile lets it propagate — so a web host that had
  stopped accepting the file would leave everything on the Pi looking perfect while the
  live page quietly went stale.
- **Nothing was copying the database anywhere.** Found on 2026-09-27: the page and the
  feed are rendered output, the code is in git, and Plex keeps its own history — but the
  Apple TV keeps none, hand-typed entries exist nowhere else, the record of what was
  *deleted* is by definition unpublished, and all of it sat on an SD card, which is a
  wear-out part.
- **The library sweep** rides on the reconcile timer once a day, and is the only thing
  that can see an episode marked watched rather than played. Its own silence would be
  indistinguishable from there being nothing to find.

So each of them records what happened, and the admin page reads it back:

```
● Plex webhook delivered 2 hours ago
● Apple TV listener polled just now
● Last reconcile 18 minutes ago
● Last library sweep 3 hours ago
● Last publish 18 minutes ago
● Last backup 7 hours ago
```

A line goes red two ways, and they are not the same thing:

- **Stale** — a heartbeat that has stopped being refreshed. Applies only to something with
  a cadence to miss: reconcile runs hourly, the sweep daily, the listener's probe every
  five minutes.
  Publishing has no cadence, so a quiet week there is a quiet week, not a fault. The sweep
  is given twice its cadence before it counts as late, since it rides on the reconcile
  timer and one skipped hour would otherwise raise two alarms saying the same thing.
- **Failed** — the last attempt raised, whatever its age. Age alone was not enough:
  reconcile could error at 10:00, still be holding a 09:00 success, and read green for
  another hour.

The webhook needs a third test, because reconcile made it *more* invisible rather than
less: with the safety net backfilling whatever it drops, a dead webhook has no visible
consequence at all — the log stays correct while the sensor rots. What gives it away is
reconcile finding anything, since every row it recovers is one the webhook should have
delivered. A recovery more recent than the last live delivery turns the line red; a
delivery after the last recovery means it came back.

One line asks a different question: **is each service running the current code?** Every
other line reports whether a thing is *running*, and a service running three-week-old code
is running perfectly — it publishes, it answers, it records its heartbeat. It just quietly
undoes whatever changed in between. The webhook and the Apple TV listener are long-lived
processes that import the code once at startup, so a deploy that doesn't restart them
leaves them publishing the old page forever. Each records when it started; the admin page
compares that against the newest modification time among `watchlog/*.py` and names anything
older. Only `.py` files count — Jinja reloads templates itself, which is part of why this
was easy to miss.

```
● watchlog-webhook started before the code last changed — restart it
```

**Anything added here should carry a heartbeat from the start.**

**Deploying is `./deploy.sh` on the Pi**, which exists because of that failure: it pulls,
runs every suite, copies any changed unit files, restarts the long-running services,
republishes, and prints the health lines. Reconcile and the backup are a fresh process
each run and need no restart. `--no-pull` deploys the working tree as it stands;
`--no-tests` skips the suites.

## Running it

Five systemd units on the Pi, all enabled at boot:

| unit | what it does |
| --- | --- |
| `watchlog-webhook.service` | receives Plex scrobbles |
| `watchlog-appletv.service` | holds the `pyatv` connection |
| `watchlog-admin.service` | the private admin page |
| `watchlog-reconcile.timer` | hourly catch-up against Plex history; also refreshes TMDb season lengths, and sweeps the Plex library once a day |
| `watchlog-backup.timer` | nightly copy of the database to another machine |

```
./deploy.sh                                             # pull, test, restart, publish
python -m watchlog.plex_history --reconcile --dry-run   # what the timer would import
python -m watchlog.plex_history --sweep --dry-run       # what the library says is missing
python -m watchlog.render                               # render without publishing
python -m tests.test_grouping   # and test_admin, test_feed, test_lead_ins, test_search, test_sweep;
                                # test_tracker and test_listener need pyatv, so the Pi
```

## Backfill

Plex keeps its own watch history, so the log didn't start from zero:

```
python -m watchlog.plex_history --dry-run   # show what would be imported
python -m watchlog.plex_history             # import it
```

Apple TV has no equivalent. `pyatv` only reports what is playing right now, so those
entries accumulate only from the moment the listener starts running.

## Configuration

Copy [`.env.example`](.env.example) to `.env` and fill it in. Every value is documented
there.

```
cp .env.example .env
```

One thing worth repeating from that file: **address the Plex host by a name, not by a
DHCP lease.** A hardcoded `192.168.x.y` works right up until the router reboots and hands
it a different one, at which point reconcile fails hourly and nothing gets logged. Watch
out for hosts with more than one active interface, too — a Mac with Ethernet and Wi-Fi
both up holds two addresses, and the wired one can be an order of magnitude faster.

## What the log cannot see

Three blind spots, and they are different from each other:

- **Apps that aren't allowlisted.** Nothing outside `APPLETV_APPS` is recorded at all.
- **Anything dropped for more than a week.** `RECONCILE_DAYS` is 7, so a play the webhook
  misses and the safety net doesn't catch inside seven days is gone, with no alarm. A
  400-day dry-run reconcile currently finds nothing missing, so this has not cost anything
  yet.
- **Episodes *marked* watched rather than played.** This is the invisible one. Plex's
  library records `viewCount` and `lastViewedAt` when you mark a season watched in the UI,
  but no session is created, so nothing appears in the play history that both the webhook
  and reconcile read. The log and Plex then disagree while both are behaving correctly.
  Five episodes of one show were found this way, all "viewed" within sixty seconds of each
  other on a Sunday afternoon.

The **library sweep** closes the third one. It reads `viewCount` from the library rather
than sessions from the history, and imports what is missing — with the timestamp being
when the box was ticked rather than when the thing was watched, which is a real loss of
fidelity and still better than the log calling a finished show abandoned. Those rows carry
`source = plex-sweep` so they can always be told apart. It runs daily from the reconcile
timer, since a full library listing is not worth doing hourly.

Two things bound it, both learned by running it:

- **It stops at the log's first event.** Plex trims its play history but keeps `viewCount`
  forever, so an unbounded sweep finds not a few marked episodes but every play Plex has
  forgotten the session for — 383 of them here, back to 2021. `WATCHLOG_SWEEP_SINCE`
  moves the floor if that is ever wanted.
- **Declining is recorded, not implied.** Marking a whole series watched for the benefit
  of family or friends is a normal thing to do to a Plex library, and it is not viewing.
  Anything the sweep is told not to take is imported *hidden* — a decision the sweep
  already respects, since it never resurrects a hidden row, and one the admin page can
  undo. Leaving it out instead would mean being offered it again every day forever.

## The backup

`watchlog.db` is the only thing here that cannot be rebuilt, and it lives on an SD card.
`watchlog-backup.timer` copies it nightly to another machine in the house, over SSH with a
key that exists only for this and is restricted to the Pi's addresses.

**Where the copies live:** `adam@plex-mini.local:~/Backups/watchlog/`, one file per day
named `watchlog-YYYY-MM-DD.db`. Re-running on the same day overwrites that day's file
rather than piling up. At ~280KB each and `BACKUP_KEEP=14`, the whole set is about 4MB.
Host, path and count are all set in `.env` (`BACKUP_HOST`, `BACKUP_PATH`, `BACKUP_KEEP`);
`BACKUP_PATH` is relative to the login home directory on that machine.

Three things make it a backup rather than a hope:

- **SQLite's online backup API, not `cp`.** Both sensors write whenever something is
  watched, and copying the file out from under a writer can capture a half-finished
  transaction.
- **`PRAGMA integrity_check` before it is sent**, and a copy that fails is deleted rather
  than shipped. A backup nobody can restore is worse than an obvious absence, because it
  stops you looking.
- **The arriving file's checksum is compared to the local one**, so a truncated transfer
  is caught now and not on the day it is needed.

It keeps `BACKUP_KEEP` copies and carries a heartbeat like everything else, so a backup
that quietly stopped shows up red rather than being discovered when it is too late.

Deliberately **not** the web host: this file holds the entries deleted from the published
page, and anywhere public would undo the deleting. It is also one house — this covers the
card wearing out, not a fire.

To restore, stop the writers, put the file back, and start them again:

```bash
sudo systemctl stop watchlog-webhook watchlog-appletv
scp adam@plex-mini.local:Backups/watchlog/watchlog-2026-09-27.db ~/Projects/watchlog/watchlog.db
sudo systemctl start watchlog-webhook watchlog-appletv
```

## Known limits

- **Netflix has no automatic path.** Not a design choice: the Apple TV reports no metadata
  whatsoever for Netflix, and a browser is invisible to `pyatv` anyway. Scraping the
  viewing activity page was always the most fragile thing in the design, and typing an
  entry takes seconds, so it stays unbuilt.
- **Apple TV+ entries arrive without season or episode.** The device reports a series name
  and nothing more. They can be filled in by hand.
- **The Apple TV listener only sees the living-room box.** Plex is observed at the server
  and so covers every client; the Apple TV is observed at one device. Watching Apple TV+
  on a laptop or a phone is invisible.
- **The `titles` cache is keyed on the normalised title alone**, which is not unique across
  media types — `Furious` the 2026 series and `The Furious` the 2026 film share a key. Both
  arrived from Plex with ids attached so neither has been bitten, but a film and a series
  that both needed resolving would poison each other's cached id.

## A note on what's public

The code is public. The data is not, and the split is deliberate:

- **`watchlog.db` is gitignored.** It holds every watch event, including ones deleted from
  the published page. Committing it would republish exactly what a delete was meant to
  remove.
- **The rendered `watchlog.html` is gitignored too.** It's generated output, and its git
  history would become a permanent record of every entry ever deleted.
- **Apple TV pairing credentials and the NFSN SSH key never enter the repo.** Keys live in
  `~/.ssh` on the Pi and are referenced by path.

The published page is the only thing anyone is meant to see, and deleting from it should
actually mean something.
