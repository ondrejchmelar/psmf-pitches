# CLAUDE.md — working notes

Measures the painted pitch at each PSMF fixture venue from Prague orthophoto
imagery. Read this before changing the detector; most of it was learned the
hard way and several "obvious" fixes here are wrong.

## Layout

```
scrape_psmf.py      our fixtures + venue directory -> data/fixtures.json, data/venues.json
scrape_season.py    every team's fixtures          -> data/season.json
scrape_history.py   every team's past seasons      -> data/archive/, data/hist/
data/extra_venues.json  venues not on the fixture list (our training pitch)
measure_pitches.py  segment turf, fit the lines    -> out/measurements.json, out/*.png
diagnose.py         how far is each edge off?      -> out/diag_*.png
make_table.py       our season table               -> out/table.md, out/table.json
build_page.py       the published site             -> docs/ (html, img, data)
data/overrides.json the per-venue human input      (the important file)
```

The document is a real one — doctype, `<html lang="cs">`, head, body. It was a
bare fragment for a long time, which browsers cope with and link-preview
scrapers do not: WhatsApp was showing the title with the whole stylesheet run on
after it. The head carries Open Graph and Twitter card tags, all of them before
`<style>` so a scraper that reads only the first few kilobytes still finds them,
and `docs/og.jpg` is a 1200×630 crop of Motorlet with its measured rectangle —
built by `preview_card()` alongside the photos, so `--no-images` keeps the
committed one.

The page is served in four pieces: index.html is the shell plus the venue
records (60 kB), docs/img holds the photos, docs/data/teams.json the fixtures,
fetched after the pitches are on screen, and docs/data/h-<hash>/ a small file per
team of past meetings, fetched only when one is asked for. It was one self-contained
file until that meant 4.6 MB before the first pitch appeared. Each names
itself after a hash of its own contents — `MOTO1.cae3f104.jpg`,
`teams.b37b70e8.json` — so a URL changes when and only when its content does; a
dated `?v=` expired everything on a date roll and nothing on a same-day
re-measure, and some caches drop query strings anyway. The previous teams file
is kept alongside the current one — as is the previous history directory —
because for a few minutes after a build a reader can still hold an index.html
that asks for it. "Previous" means whatever the index.html being replaced points
to, not the newest by mtime: a CI checkout gives every committed file the same
mtime, and sorting on it kept one stale pair for days while deleting the file
readers actually held.
Opening index.html over file:// leaves the
picker empty — serve it instead.

Every measured ground is on its own page, `docs/hriste/index.html` (served as `/hriste/`, with `<base href="../">` so the photos resolve from the root), built in the same
run from the same venue blob, CSS, card and footer (`VENUE_JS`, `THEME_JS`,
`FOOTER`). It used to be the foot of index.html, the same forty cards under every
team; now a team's "Hřiště tohoto týmu" links to it, and a line where it stood
does too. The card bar is scaled to the largest ground on both pages.

The page is for the whole league, not just us, and it is in Czech: every venue
in the directory, every team's fixtures, and the team picked in the browser.
The choice goes into the URL as psmf.cz's slug (`?team=zde-je-misto`) so a link
shares the view — every slug is unique, and the older `?team=Name (7-G)` links
still resolve, by label and then by bare name — and each
pick is a history entry so Back returns to the team you were looking at.
Clearing replaces rather than pushes: it undoes a choice instead of making one,
and as an entry of its own it made Back land on the empty page you had just
left. Typing to filter does not touch the URL at all, so no entry is one the
reader did not ask for. Our
training pitch is measured but kept off the page — it is not a PSMF ground. It renders
client-side from one JSON blob because the file is mostly data-URI imagery —
rendering the cards in Python would repeat each venue's image once per team
that plays there. `scrape_season.py` is ~940 requests, one per team, because a
division page carries only a window of the schedule; run it rarely and leave
the pause in.

It walks four competitions: the Hanspaulská plus the veteran, super-veteran and
ultra-veteran leagues. They cost only their fixtures — every ground they play on
was already measured for the main league, all 39 codes of it. Futsal is left
out, being played in halls no orthophoto can see into. Division names repeat
across competitions, so a label carries the competition ("Vet 3-B"); the main
league keeps a bare division, which is what people call it and what
already-shared `?team=` links contain. `--colours-only` refreshes just the jersey colours, which is one
request per division rather than per team.

Every fixture row can open the day's programme at that ground, in a dialog — what is played
before and after, on the neighbouring pitches too. The index is built in the
browser rather than shipped: every match is already in the blob twice, once from
each side, so it costs a pass over the fixtures instead of another 400 kB.
Grouping is by venue *name*, which puts Pražačka 1-3 and Mikulova 1-4 together
and keeps Běchovice 2 apart from SC Běchovice. Teams in the list are links, as are opponents in the
fixture table itself, so a friend's fixtures are one click away. The dialog is
not a row inside the table on purpose: the table carries a 720px minimum and
scrolls sideways on a phone, and a nested row inherited that.

Each team's fixtures export as an `.ics`, built in the browser from the same
blob. Times are written floating — no zone — because every match is in Prague
and 19:15 should stay 19:15 whatever the reader's calendar is set to, including
across the October clock change. Events carry a stable ASCII UID, so
re-importing a refreshed file updates the entries instead of duplicating them.
Lines fold at 75 *octets*, not characters: a Czech diacritic is two of them, and
counting characters left a third of the lines over the limit.

Results ride along in the fixture rows, turned round so the picked team's goals
come first: psmf.cz writes every score home:away, so an away win arrived as
"1:7" coloured green, which reads as a hiding until you work out which end is
yours. The whole table is that team's, so the score is read from its side and
needs no home/away marker to say so — an away tag beside every second opponent
was tried and is noise. In the source it is still home:away. A score is written twice — first a provisional one a player
phones in, then the referee's official result, which is not always the same
number. psmf.cz greys the provisional (`is-gray`) and marks the official
`is-result`, so `parse_fixtures` reads the score cell's classes and sets
`official`. Anything it does not recognise counts as *not* official, which
matters: if that detection is ever wrong, the refresh keeps asking instead of
trusting a number too early, and the behaviour degrades to what it did before.

`scrape_season.py --results` re-reads, within a ten-day window, every team with
a match not yet marked official. That is ~900 teams while nothing is marked and
~300 once results start being confirmed — it gets cheaper on its own.
A re-read that comes back blank never erases a score already held:
psmf.cz blanks matches for days between the provisional and the official result
(265 vanished from the page at the end of September, and one official result
went too), so the old number stays and, still unofficial, keeps being asked
about. `--missing-only` is the cheap pass for teams with no score at all. The window is
what stops it growing: a result that never gets recorded would otherwise keep
its two teams in the queue for the rest of the season.

The provisional/official split was verified only in the direction that could be:
every score in the finished spring season reads as official. No provisional
result existed anywhere on the site to test against.

`.github/workflows/refresh.yml` runs that twice a day and rebuilds the page.
Its commit step retries a rejected push with `git pull --rebase -X theirs`, and
the `theirs` is load-bearing: during a rebase that means the commit being
replayed, i.e. the page this run has just built. A plain `--rebase` cannot
survive, because docs/index.html is generated and both sides rewrite it, so it
conflicts every single time. That is what broke the re-run of 15 September — a
re-run starts from the original run's commit, so it is behind before it begins,
and the fallback had no way to recover.
It installs `requests` and `pyproj` and nothing else — `build_page.py
--no-images` reuses the committed photos and imports opencv only when it has to
write one, which is why measuring stays a local, by-hand job. The image cache
stamp is a hash of `out/measurements.json`, not its mtime: a fresh CI checkout
would otherwise stamp every photo with today and expire every reader's cache
nightly for nothing.

Every team's group table sits behind tabs in the team's heading — Rozpis |
Tabulka (`?tab=tabulka`, replaced rather than pushed, so Back still means the
previous team; the old `?tab=umisteni` lands there too), from psmf.cz's **výsledná**
table rather than the průběžná one or our own count: it carries point
deductions (27 sides had some by December, Pražská eS on −2), and it already
orders ties by the rules — head-to-head mini-table, then goal difference — where
průběžná uses goal difference alone and put Bandidoz above Kluci z Vršovic in
7-G. `scrape_tables.py --current` reads it for the season in play, one request
a group, in the daily job; `build_page.py` keeps those out of the career
placings, since a December fourth place is not a finish. Who goes up and down is
`ZONES` in build_page.py, copied by hand from the four Propozice pages on
psmf.cz/vyveska — places, not counts, because they are not regular (SVL's top
league drops only 11th, UVL's drops 9th and 10th of ten, and 6th/8th HL and 4th
VL send their best thirds up across groups, ranked without head-to-head).
**Re-copy it every season.**

Its Výhled column says what each side is still playing for — postup jistý,
hraje o postup, hraje o záchranu, sestupuje — with the places it can still
finish beside it, and nothing at all while that is every place in the group —
early in a season it is, for everybody, and a column of "hraje o postup" says
nothing. The same table draws the range as a bar over the zones, a dot where
each side is now — what English football calls the permutations — and Zbývá,
the next match, with the rest behind a "+N" that opens on hover or tap. All of
them listed made a row seven lines tall in October. Those two were a third tab,
Možná umístění, until it was merged in; on a phone they are past the sideways
scroll. The popover class is `.nx`: `.more` is taken by the programme button. The range comes from every
win/draw/loss combination of the matches left (up to 3^11, else plain point
bounds), ties split by mini-table points where those decide and left open where
goals not yet scored could. Ties follow the whole of SŘ čl. 10 (`tieCmp`):
mini-table points; with four or more level, the meeting of the two still level;
the mini-table's goal difference and goals; then the season's goal difference
and goals; past that a play-off or the lot, which reads as open. Goals still to
come are known only by their sign, so each step compares the *range* of (y − x)
— a 1:0 between the two counts +1 to one and −1 to the other, a draw adds the
same to both — and a step that can only say "above or level" hands over to the
next, which settles it only if it points the same way. That narrowed Zavináč
in 7-G from 8.–12. to 8.–11.

**`tests/race.test.mjs` is what says this is right** (`node --test
tests/race.test.mjs`, ~1 min, also run by `.github/workflows/tests.yml` on any
change to build_page.py). It lifts `tieCmp`, `tieBase`, `groupRace` and
`whatIfScen` out of build_page.py as shipped and checks them against an oracle
that knows nothing of ranges: it plays out real scorelines (1:0, 9:0, 9:8, 40:0,
0:0, 6:6, 40:40 …), builds the final table by the rules as written, and records
where everyone finishes. The engine must never be narrower than that (sound),
and on 7-G as of 4 December it must be exactly that (tight), for all 12 teams
and all 729 patterns; the cells of our own grid are asserted by hand too. 150
random small groups with low scores, so ties pile up, are checked for soundness
and stay within ~50 loose ranges. One reading is ours: in a mini-table of four,
three still level is not spelled out by the rule; the oracle skips those.

With two rounds or fewer left, a "Co když…" grid sits above the table for the
picked team, when it can still reach a zone: its own next result down the side,
across the top the one other match that settles most of what is open, each
cell the outcome and places. Where a third match still decides, the cell says
"záleží" and a footnote names that match. A záleží inside a footnote splits
again on the next match that decides it, one result a line and the next match
indented under it, always open, until every line is settled or no single match
can settle it (three levels at most); chained footnote numbers and
tap-to-open were mocked for Žlutý balet in 5-I and turned down for this. Results of that match that lead to the same verdict are
one line, their places joined ("vyhraje nebo remizuje → bez postupu 3.–6."),
identical footnotes share a number, neighbouring cells with the same settled
verdict become one wide cell, and a cell no single match can settle carries a
`*` ("rozhodne víc zápasů najednou") rather than a footnote of three "záleží".
The match across the top is the one that leaves the fewest cells undecided, or
the team's own second match when it has one. A list/tree and a tap-for-detail
grid were mocked up for 5-I in December and turned down for this. It walks every combination (3^12 at
most, ~150 ms) for the picked team only. A third in the 6th/8th HL or 4th VL is
its own zone, "možná postup", since it may go up across groups. A side with
nothing at stake gets no grid. A past match with no score is dropped once the table says both
sides have played their count — that is a forfeit our copy has not caught.

Forfeits are written "6:0 k." on a team page, and until December the score
regex wanted the cell to be exactly digits:digits, so ~400 forfeits read as
never played. `parse_fixtures` now takes the score and sets `forfeit`. The
results job only looks ten days back, so the old ones were fetched once with the
refresh workflow's `window` input (`--results --missing-only --window 120`).

`scrape_tables.py` reads the final standing of every division of every season
into `data/tables`: 144 seasons, 36,426 finishing places, 3.2 MB, for 3,228
requests. A team page never carries a table — where a side finished and on how
many points is only on the division page, behind `?cmd=tables&…&type=final`,
which answers with the whole group at once. Twelve teams a request is what makes
it affordable; the same coverage from team pages would be twelve times the walk.
`league` is the number in the division slug and `group_id` its letter's
position, but `competition` and `season` are internal ids that are not
derivable — veteran spring 2026 is season=10, super-veteran the same spring
season=21 — so each season is probed once and the ids read off the link the
division page would have called itself.

Those tables are also on the page: the Tabulka tab has a season picker
(`?sezona=p2025`) going back through every finished season the team played,
fetched per competition-season from `docs/data/p-<hash>/`. The stripe is today's
`ZONES` applied backwards; the last column is what really happened, the division
each side played the next season, from `data/archive` — sides turn promotion
down, fold or get moved, so that column is the record and the stripe only the
rule. Rows carry the team's name last (`[place, slug, P, W, D, L, score, pts,
name]`); tables read before names were kept fall back to names from data/hist.
`.github/workflows/tables.yml` re-reads the seasons without names
(`--unnamed`), on demand, at night.

That gives every team a placing per season, and the career paragraph a real
top and bottom: **the league first, the place within it second**, because
fourth in the 6th is a better season than third in the 7th and ranking on the
place alone said otherwise. Titles get their own clause when there are any. The
card under the fixtures draws the whole thing as a line — league down the y
axis, one dot a season, coloured by how it ended — from `cr` in the per-team
file. The line comes from `data/archive`, which is complete, so it is unbroken
even where a dot is hollow because no table was played (jaro 2020) or none has
been yet.

Each dot carries its place above it, so the chart reads without touching it;
the years run along the floor and the leagues down the left, inside the drawing
rather than in strips around it. All of it is stroked in `var(--ground)` with
`paint-order:stroke`, so a label the line runs through stays readable and the
line is not cut.

The chart does not shrink to fit a phone, it scrolls — `.crscroll`, which is
`.scroll` without the frame, since a drawing has its own edges. SVG text is in
user units, so a viewBox scaled to 0.6 takes the labels down with it and a
place beside every dot would have been unreadable. Wide and scrollable keeps
them the size they are on a desktop, and matches what the tables already do.

Every dot carries its whole row — group, place, played, W-D-L, score, points —
in a tooltip that follows it, on hover and on tap. It was a line under the
chart, which on a phone is behind the finger that asked for it. Above the dot by
default, under it where there is no room (the top league), and clamped to *what
is on screen* rather than to the drawing: the chart is wider than a phone and
scrolls, so pinning the tooltip inside the drawing put it off to the right along
with the far end of the career. On narrow screens it folds onto two lines. A
4.5px dot is nothing to aim at with a thumb, so each has a second invisible
circle of r=13 over it carrying the pointer and the text; `<title>` stays on it
too, for anything that only does tooltips.

There are two ways a dot can be hollow and they read differently. The current
season has no table yet — "zatím bez tabulky". **Jaro 2020 has none at all**, in
any competition: 720 rows across 60 divisions, every one of them nought, and
`type=actual` is empty too, so this is psmf.cz's own gap, not the scrape's. The
matches were played — our team has all eleven with scores — but no standing was
ever published, and nobody moved: 686 of 709 teams were in the same league that
autumn, against 284 who moved a year earlier. So that one says "bez tabulky",
and the note under the chart says why.

`.crwrap` needs its own `min-width`, matching the chart's. As a plain block it
takes the scroll container's width — 394px on a phone while the drawing inside
overflows to 620 — and the tooltip is then clamped against the wrong edge.

The tooltip was briefly a paragraph called `.pick`, which is the team picker's
box, and it quietly inherited that border and background. Names in this file's
CSS are one flat namespace; check before adding one.

The footer carries a privacy note, because the page publishes amateurs' names.
It says who runs it, that it is non-commercial, which teams are named and in
what terms, that nothing leaves the page and visits are counted without cookies,
and how to be taken off. **`data/opt-out.json` is what makes that last part true**: names
in `players`, and whole sides in `teams`, are dropped at build time from every
squad table and from the counts beside them, so a refresh cannot bring anybody
back. Yellow Dildos B are in it — their line-ups are still on disk and their
head-to-heads still work, but nobody from that side is named. The match itself stays —
that is the league's record, not ours — only the name goes. Tested by putting a
name in and watching the team's 301 matches stay 301 while the squad went from
21 people to 20.

Visits are counted by Cloudflare Web Analytics, as on parainsights, and with
the same site token: Cloudflare keys a site on its hostname and both are served
from ondrejchmelar.github.io, so they share one dashboard and are told apart by
path. The beacon is loaded only on that host, so a page served locally neither
counts nor calls out. It sets no cookie and stores nothing in the browser, which
is what lets the privacy note stay true.

psmf.cz is credited in the same footer as the source of the fixtures, results,
line-ups and referee write-ups, and linked from the privacy note as the place to
get an underlying error fixed. There is no terms-of-use page on psmf.cz and
`robots.txt` disallows only `/cms/`, so nothing here is against a stated rule —
but silence is not permission, and asking them remains worth doing.

`scrape_history.py --detail` keeps the rest of a match block as well: who
played, who kept goal, who wore the armband, who scored and in which minute,
who was booked, and who the referee marked as the best on the pitch. It re-reads
whatever it is given, since the files already on disk do not have it. Four teams
have been scraped that way — Zde je místo (32 seasons), Yellow Dildos A (29),
Yellow Dildos B (28) and Yamato Day 22 (9), of which B is opted out of being
named; ask for another with `--slug <team> --full --detail`. `squad()` in
build_page.py keeps it **per season** rather than added up, and the browser adds
whichever range is asked for: a career total is a poor answer to "who plays
now" when a team is on its fourth generation. Two selects, from and to, opening on the
whole history and sitting directly above the table they filter; the chart dims
the seasons outside the range, so the two halves of the block read as one thing.
The range and the sort live in a closure rather than in the DOM, because the
selects and the headings are inside what gets redrawn.

Every column sorts. A new column starts the way that column is worth reading —
names up, counts down — and clicking it again turns it round; appearances break
every tie so equal counts do not come out shuffled. Names sort by surname, since
psmf.cz writes "Jméno Příjmení" and a squad list ordered by first name is one
nobody scans. Out of it come the record, the biggest
win and heaviest defeat, and every player named in a line-up with their
appearances, goals and man-of-the-match marks.

psmf.cz books an own goal to a player called `OG`, who appears on no team sheet
anywhere. Anyone with no appearance at all is that rather than a squad member,
so they are kept out of the table — but the goals happened, and the intro line
says how many. Keeping goal is a count, not a
label: three men have kept 254 of the 301 between them, but outfield players
stand in often enough that "brankář" beside a name would be wrong. psmf.cz puts one name before the dash
and the rest alphabetically after it, and that name is the keeper.

**This was once "fixed" and should not be again.** Yellow Dildos A's first name
is their captain 61% of the time and scored in 17% of their matches — Daniel
Mareš, 161 line-ups in goal and 88 goals — against 1% and 1% for ours. That
looks like a team writing its captain in the keeper's slot, and the column was
gated on a heuristic because of it. The team confirmed he keeps goal: he is
captain *and* keeper, and in this league the keeper plays out. The convention
holds everywhere; the outlier was a real goalkeeper who scores. Keeper and captain are
tags rather than columns, because each is one or two people for years at a time
and a column of blanks says less than a word beside a name. Half a player's
matches in goal earns a glove, a fifth of them with the armband earns a C, and
both carry a five-match floor so a stand-in does not qualify inside a narrow
season range. Daniel Mareš wears both. They are drawn rather than written
because the words were as wide as some of the names they followed.

The seasons cell is a button: it sets the range to that player's own first and
last, which is what you want the moment you are looking at him. Twenty-one
people over sixteen years for us, sixty-seven for Yellow Dildos A, and it exists
nowhere else — psmf.cz has no career
page for anybody, and a season's line-ups are only on that season's page.

It rides in the same per-team file as the head-to-heads and is drawn when that
arrives, so the fixtures never wait for it; `sq: 1` on the team record is what
says to ask. Going league-wide would mean the full crawl (15,600 pages) and
`data/hist` at perhaps 90 MB — and it would publish appearance and scoring
tallies for every amateur in the league, which is a different thing from a
single match report even though every number in it is already public.

psmf.cz keeps no description of a team — no founding date, no history, nothing
on its page but the season you are looking at, and the one club link it offers
points at `mujtym.psmf.cz`, which no longer resolves. The one biography the
league does keep is `data/archive`: which division every slug was in, every
season back to 2007. `bio()` in build_page.py turns that into the paragraph
under each team's heading — how long they have been here, the highest and lowest
league they have reached and when they were last there, and whether this season
is a step up or down. It costs no requests; the archive was built for finding
teams in the first place.

The wording stays descriptive on purpose — "letos o ligu níž než loni", never
"sestoupil", and never a count of places. How many go up is not a rule anybody
published; it is whatever balances the books that season, and it changes with
the level (Hanspaulská, per group, seasons since 2017):

| liga | nahoru (medián, rozsah) | dolů |
| --- | --- | --- |
| 2. | 1 (1–1) | 2 (1–3) |
| 4. | 2 (2–3) | 3 (0–3) |
| 6. | 3 (1–4) | 3 (0–3) |
| 7. | 4 (2–5) | 3 (0–3) |
| 8. | 4 (2–6) | — |

Going down is close to a rule: of 2,573 relegations, 2,556 are from the bottom
three places. Going up is not — 1,286 from 1st, 1,085 from 2nd, 787 from 3rd,
382 from 4th and 66 from 5th. So a fourth place going up is ordinary in the 7th
league and impossible in the 2nd, which is why nothing on the page claims a
promotion or names a number of places.

The top of the pyramid is fixed — 1 group, then 2, 4, 6, 9, 12, 12 — so the
flows up there are tightly constrained. The bottom is the shock absorber: the
8th league carries 13 or 14 groups depending on the season, takes almost every
new team (20 of 34 entrants in one transition) and loses the most to teams
folding. Podzim 2025 to jaro 2026 it sent 54 up and took 32 down, plus 20 new
against 10 gone — net twelve teams short, which is exactly the group it lost,
14 down to 13. That is why the 8th promotes four a group and the 2nd promotes
one: not depth, but who has room.

A handful of moves are neither: 95 of 33,883 jump two levels or more, and the
extremes — 2-A to 8-L in one step — are a side re-entering at the bottom, or a
slug two different clubs have held. That last one is worth remembering, because
the career model assumes one slug is one team.

Everything it says is scoped to psmf.cz's records, which start in jaro 2007
and know a club only by its current slug. A Facebook admin read "Hraje od jara
2011" for TJ Bohemia Chips 1980, a club playing since 1981 and once champion,
as nonsense, and he was right: they were "Bohemia Chips TJ A" in 2007. So the
paragraph says "v záznamech psmf.cz … pod tímto názvem", a side whose first
season is above the 8th league is said to have probably played under another
name (AVE Cars, top of the 1st in its "first" season after Hoverla Žák), and
first in the 1st league is a title of its own ("vyhrál 1. ligu, tedy celou …"),
not one more group won. There is no older history anywhere on psmf.cz.

Two more things it is careful about. A team already present in the oldest archived
season has been here longer than can be said, so it reads "od jara 2007 nebo
dřív" rather than naming a start it does not know. And the season cited beside a
league is the *most recent* one at that level, so it says "naposledy" — without
that, "6. liga (podzim 2025)" reads as the only time they were ever there.

`scrape_history.py` is the back catalogue: every team's past matches, with the
paragraph the referee wrote about each. psmf.cz keeps the whole archive back to
2007 but links a team to none of its earlier selves — the `<` arrow on a team
page reaches one season back at best, and often not that; ours skips straight
over podzim 2025, which we certainly played. Nothing on the site answers "where
was this team in 2015?" either.

So the first pass builds that answer: for every season of all four competitions,
walk its division pages and write down which division each slug was in, into
`data/archive/<season>.json`. That is 3,849 requests once and 2.5 MB, after
which finding any team in any season is free.

The second pass reads team pages, one file per team under `data/hist`. It does
not read every season a team played: that is 15,600 pages for the main league
alone, and all the page ever shows is what happened the last time these two met.
A season in which none of this year's opponents was in the same division cannot
hold such a match, and the index above says which those are before a single
request — that cuts the walk to about a third. Each file records the seasons it
has actually been given and whether that is all of them (`seasons`, `complete`),
so an interrupted run resumes where it stopped, a re-run costs nothing, and
`--full` tops one team up to its whole past later. Ours was read that way: 9
seasons under the filter, then 331 matches over all 32 with `--full`.

A team is searched only within its own competition: the veteran leagues keep
their own archives, and a side that moved between them reads as two teams, which
is what the league's own slugs say. Four seasons in a row without it ends its
walk — teams do sit one out, and jaro 2021 did not happen at all.

The payload is the referee's write-up, under `Detaily utkání` on a finished
season's team page; the half-time score is there too. Both are written
home:away, which flips meaning every other line in a one-team history, so the
page turns them round to ours:theirs and says `doma`/`venku` beside them.

Two pieces of that reach the browser, and the split is the point. The balance
itself — `0–1–3` against Tohle není hokej? — is three numbers hung on the
fixture in teams.json, so the chips are in the table the moment it is drawn. The
matches behind them are a file per team under `docs/data/h-<hash>/`, fetched
only when a chip is opened and kept for the session: the league's write-ups are
29 MB and nobody reads more than the team they picked. Only the pairs that
actually meet this season are shipped, which turns that into 2.4 MB over 819
files — 2.9 kB each. 4,305 of the 10,214 fixtures have a balance to show.

The season being played is excluded when the balance is counted. Its own
fixtures are in the history file too, and without that they would come back as a
previous meeting on their own row.

This is not in the daily job. A head-to-head only changes when a season ends,
which is why it is in the new-season runbook below and nowhere else. The pause
defaults to a second: this walks thousands of pages of somebody else's small
site, and there is nowhere to be in a hurry to. The whole league was 3,849
index requests and 6,304 team pages, about three hours.

The cards show every photo in one square box. Left alone they run from 1.6:1 to
0.6:1 — a pitch is as tall as it is aimed — and a row had Aritma three times
Meteor's height. They are cropped, and the crop is centred on the measured
rectangle rather than the middle of the picture: at Hrabákova the pitch we play
is the top third of a parent field and centring frames the two we do not.
`focal()` in build_page.py works out where that rectangle sits by repeating the
framing `pitch_crop` used — both rectangles plus 12 m of padding, clipped to the
tile — and hands the browser an `object-position`. **That 12 m is written down in
two places**: change `pad_m` in measure_pitches.py and every card silently crops
off-centre.

The whole pitch always survives the crop. `focal()` returns the offset that
*centres the rectangle in the visible window* — `(c - side/2) / (dim - side)`,
not the rectangle's position in the picture, which is a different number — and
clamped, that contains the rectangle whenever it fits at all. Where it does not
fit, `focal()` returns None and the card falls back to `object-fit: contain`:
the photo is scaled down inside the square instead of being cut. One ground
needs that, Aritma, whose pitch is 54.9 m long in a frame 48 m wide; cropping it
square would take the goals off, and the goals are the point.

`.card figure` carries `min-height:0`, and must. It is a flex item, a flex
item's automatic minimum size is its content, and the content is the whole
photo — so `aspect-ratio` was quietly ignored for every picture taller than it
was wide, which was half of them, and only the landscape ones came out square.

The fixture table is seven columns, and was nine. Plocha went because the card
below repeats it; the programme chip moved into the ground cell, where it reads
as part of the ground rather than a column of its own; and the kick-off sits
under the date instead of beside it. The results column stands all season with a
dashed empty slot per unplayed match: it was left out until the first score
arrived, and a column that appears in October reads as a change rather than as
a promise. The opponent and ground cells are flex lines rather than inline text:
as inline they sat on the baseline at four different heights and broke between
any two of them. `width:max-content` makes the table ask for the width that
keeps each cell on one line; under 640px that is dropped so the badges fold —
but never the names, because "Orange / Predators B" over two ragged lines was
what looked broken, not a shirt and a balance on a line of their own
underneath. Both cells fold there whether they need to or not — the
name, then the badges under it — because most rows fold anyway and a column
that folds only sometimes looks worse than one that always does. The
table is ~695px on a phone and scrolls, which it always did.

Jersey colours come from each division's `dresy` page, in the league's own
words — "bílá, černá", "modro-žlutá", "tmavě modrá". `colours()` in
build_page.py turns them into swatches by matching stems, since the halves of a
compound are inflected. The comma matters: the league writes the shirt
first and the shorts after it, so "bílá, černá" is a white shirt over black
shorts, while a hyphen describes one two-tone shirt, "bílo-červená". Only the
shirt decides a clash — nobody is told apart by their shorts.

A clash is RGB distance under 120 of a possible 441: crude, but it makes the
calls people make on the pitch (navy against black, red against maroon). A
two-tone shirt gets a second look — white-red against white-blue-yellow share
their base but the second colour separates them, so that is not a clash, while
plain white against white-blue still is, having no second colour to save it.
Only away fixtures are flagged, because that is the side that changes.

## New season, from scratch

```bash
./.venv/bin/python scrape_psmf.py "https://www.psmf.cz/souteze/<season>/<group>/tymy/<team>/"
./.venv/bin/python measure_pitches.py --auto-layer   # drop --auto-layer once layers are pinned
./.venv/bin/python diagnose.py                       # check every edge
./.venv/bin/python make_table.py && ./.venv/bin/python build_page.py
```

`scrape_psmf.py` filters the fixture list to rows where our team is one of the
two named sides — the team page also lists other teams' matches at the same
venue and day, which is easy to miss.

Venue codes carry over between seasons, so an existing entry in
`data/overrides.json` usually still applies. Only genuinely new codes need work.

### The history, once the new draw is out

```bash
./.venv/bin/python scrape_season.py                     # the new season first
./.venv/bin/python scrape_history.py --all --seasons 2  # the season just ended
./.venv/bin/python scrape_history.py --all              # then the new pairings
./.venv/bin/python build_page.py --no-images
```

In that order, and both `--all` runs are needed.

`--seasons N` forces a re-read of the N newest seasons *on the site*, whether or
not the files already have them, because a finished season's scores and
write-ups keep arriving for weeks after its last match. Two, not one: once the
new draw is up it is the newest season, so the one that just ended is second.
Nothing else in the tool re-reads a season it already holds.

The plain `--all` then reads whatever the *new* draw has made relevant. The
filter is "was one of this team's opponents that season in its division", so a
new fixture list asks about seasons no previous run had any reason to fetch.
Everything already on disk is skipped, so this is far cheaper than the first
time.

Three things make it cheap and none of them should be undone lightly:

* `data/archive/` is committed. Rebuilding it is ~3,900 requests for something
  that cannot change — a finished season's divisions are fixed. Only the new
  season's own index has to be built, which happens on its own.
* `data/hist/` is committed: 822 files, 66,000 matches, 29 MB. Deleting it means
  another three hours of somebody else's bandwidth.
* Teams are matched by psmf.cz's own slug. A club that renames itself gets a new
  slug and reads as a new team with no history — the site does the same, so
  there is nothing better available. Watch for it if a rivalry you expect comes
  up empty.

New teams in the league simply have no file; they get no chips, which is
correct. `build_page.py` warns about nothing here — a missing file is the normal
case for a side in its first season.

## Adding a venue

1. Run `measure_pitches.py --codes NEW1`. If it says "not in the venue
   directory", the code is missing from psmf.cz/hriste — nothing to do here.
2. Look at `out/NEW1.png`. The PSMF GPS point is one per *areál*, so a
   multi-pitch ground will grab the wrong blob or merge two.
3. Add a `roi_m` to `data/overrides.json`: `[x_min, x_max, y_min, y_max]` in
   metres from the GPS point, x east, y south. Make it stop in the gap between
   pitches — if the ROI clips into a neighbour, the blob fills the ROI, scores a
   perfect rectangularity with zero border support, and is rejected.
4. Run `diagnose.py --codes NEW1` and nudge until every edge reads ~0.0.

### A venue that is not on the fixture list

Our training pitch at Újezd is measured for comparison. Non-PSMF venues go in
`data/extra_venues.json`, not `data/venues.json`, because `scrape_psmf.py`
rewrites the latter wholesale and would drop them. Give the entry
`"training": true` and it is measured automatically, kept out of the fixture
table, and shown on the page as a scale comparison.

### overrides.json keys

| key | what it does |
| --- | --- |
| `roi_m` | isolates the pitch we play from its neighbours |
| `layer` | which capture (see IPR_LAYERS); leaf-off wins wherever trees are |
| `fit_out_m` / `fit_in_m` | touchline search band, for grounds with a bright kerb |
| `sections` / `section_index` / `first_end` / `goal_flush` | numbered cross-pitches |
| `section_gap_m` | widest run-off to allow *between* cross-pitches (0 = they touch) |
| `section_edges_m` | the section boundaries as measured, when no fit can find them |
| `pitch_m` | the whole pitch rectangle as measured, when no fit can find *it* |
| `measure` | measure this code on a default run though we have no fixture there |
| `edge_nudge_m` | per-edge correction in metres by compass side |

Corrections belong here, per venue. Twice I tried to generalise a fix into the
detector (a two-sided turf test for HANSP's kerb; separately-normalised chroma)
and both regressed every other ground while not fixing the target.

## Traps

**Turf saturation is LOW, not high.** Artificial turf reads S≈30 and smooth
(local sd≈5); trees read S≈60 and textured (sd≈15). The first version filtered
`S > 40` and found zero pitches at every venue. Hue also spans 58–105 across
these grounds, so the colour model is seeded per venue from a patch at the GPS
point and widened by its own MAD.

**Segment coarse, fit fine.** Turf segmentation runs at a fixed `WORK_RES`
of 10 cm even when the tile is 5 cm; sharper imagery raises local texture
variance and the adaptive sd threshold floods the mask. Line fitting uses the
full 5 cm.

**Three grounds, three paints.** Sterboholy's cross-pitch lines are blue,
Prazacka's are white, and Podvinny mlyn's are ORANGE — barely a luminance step,
and lost in `chroma` because that mixes both colour axes against the turf's own
noise. Orange over green moves b* and little else, which is what
`line_response(mode="orange")` scores. `diagnose.py` now asks all three and
keeps whichever has a peak nearest the edge; taking the first that finds *any*
peak let turf noise in one channel outrank the real line in another, and had it
reporting Podvinny's edges 2-4 m off when they were on the paint.

**Whole pitches are white; only sections use chroma.** Feeding chroma into a
whole-pitch fit lets turf colour noise compete with real touchlines. The
cross-pitch boundaries at STER/P2 are painted faint blue and are invisible to a
whiteness key. `line_response(mode=...)` selects.

**Search bands anchor to the initial rectangle, never the running estimate.**
Re-centring each iteration let an edge walk `in_m` per pass; MOTO4 drifted 10 m
over four iterations.

**The imagery is finer than 10 cm.** Request 0.05 m/px — the detail is real,
not interpolation. And the server sometimes returns a partially rendered tile
with a large black region instead of failing; that gets cached and silently
breaks a venue, so `fetch_crop` validates and refetches.

**Leaf-off captures.** Hanspaulka measures ~9 m short on summer imagery because
a tree shadow swallows the east end. `--auto-layer` scores captures by line
contrast, but check the result: it picked leaf-off for P2, where it breaks the
parent-field segmentation.

**`--codes` merges, it does not replace.** A partial run used to rewrite
`out/measurements.json` with only the venues it touched, silently dropping the
rest. It now loads the existing file first.

**A ground can carry two nested rectangles.** At Hostivar the pitch is the
inner one and the fit had taken the outer line on one axis and the inner on the
other, so it was too big on all four sides at once. When a venue reads as "too
big in every dimension", look for the second rectangle before touching the
detector.

**The strongest nearby peak is often not a marking.** At several grounds the
kerb or the surround outshines the touchline, which is why HANSP carries a
`fit_out_m` that starts the search inside the carpet. `diagnose.py` prints the
*closest* peak first for this reason; a stronger one 1-3 m out is usually the
surround, not evidence the fit is wrong. Confirm against the image before
chasing it.

**A section edge with no line under it keeps its modelled position.** The
division fit interpolates each edge onto its own peak, since the thirds differ
by tens of centimetres. Where the blue lines are invisible — Pražačka — the
nearest local maximum is turf noise, so `_snap` only moves an edge onto a peak
that is clearly above background. Do not drop that guard: without it Pražačka's
west edge walks 0.4 m and its hand-set nudge no longer means what it says.

**Nudge signs are inverted between opposite edges.** Apply, re-run
`diagnose.py`, confirm the offset moved toward zero. Do not reason it out.

**Compass labels, not "left".** The rectangles sit at 16–120°, so what looks
left in a north-up view is often the rectangle's south edge. `diagnose.py`
draws N/S/E/W on the image; use those when someone reports "too wide on the
left".

## Footwear

`parse_footwear()` in scrape_psmf.py reads the venue's `Obuv:` line. Both
phrasings mention lisovky, so presence alone decides nothing — the rule is
whether lisovky sits nearer "povoleny" or "zakazany" in the sentence. Same test
for AG, which Mecholupy bans alongside lisovky while the others allow it.

This season: lisovky OK at Aritma, Motorlet, Prazacka and both Sterboholy
pitches; banned at Cechie Smichov, Hanspaulka and Bechovice; Mecholupy is turf
or indoor only.

## PSMF quirks

A venue code is not always a pitch. `STER2`, `STER3` and `P2` are numbered
cross-pitches marked across one full-size field, per the venue notes ("č. 1 je
nejblíže hale", "č. 1 nejblíže kabinám"). They are found by fitting one
(offset, width, gap) triple across the whole parent so the sections stay
consistent with each other, then a goal-line pair ~45 m apart. The marked pitches do not fill the
parent and are not centred in it — at Štěrboholy the spare ground is all at the
south end, which is what `goal_flush` encodes.

At Štěrboholy the north goal line coincides with a white marking while the
other three edges are blue; that edge is therefore the one that can be located
precisely.

**Two grounds are beyond any search, and say so.** Mikulova marks four
pitches in two columns and two rows on one full-size field: two-dimensional,
so `sections` cannot describe it. Stodulky's carpet runs 30 m east past the
pitch and the pitch's own halfway line cuts the turf blob in half, so the
detector sees a fragment rather than a field to divide. Both carry `pitch_m`,
the rectangle written down in parent-frame metres — the coordinates the line
probes and `diagnose.py` print. `fit_painted` still settles the result onto the
paint, so it is a starting point, not the answer. Four venues in forty-two need
this or `section_edges_m`; if a fifth does, that is still cheaper than a
detector that can be talked into finding the wrong thing.

**Prazacka cannot be fitted at all.** Its six cross-pitch side lines are in
the imagery — 24 m apart in pairs, 5.7 m between pitches — but the parent's own
goal, penalty and halfway lines are about twice as bright, so a search wide
enough to see the faint ones prefers the bright ones (it scores the parent's
markings 5.4 against the real pitches' 4.0), and chroma sees neither: at this
ground the cross-pitch paint reads in luminance, not colour. `section_edges_m`
therefore carries the three measured pairs. That is better than the nudge it
replaced, which cancelled a wrong fit with a constant and left P2 depending on
a division search that had landed on noise. Do not try to make the search find
these; it is the one venue where the honest answer is to write the numbers down.

**Cross-pitches need not touch.** Štěrboholy's three are 23.9 m wide with 3.8 m
of spare turf between them, so each has its own pair of blue side lines — six
lines, not four. Fitted as contiguous thirds, STER2 and STER3 each took their
west edge from the *neighbour's* east line and came out 27.5 m wide, ~3.8 m too
wide on that side, with the goals visibly off-centre. `section_gap_m` lets the
(offset, width, gap) fit find the real pairs; leave it out and the sections
share edges as Pražačka's do. A block of gapped sections no longer starts near
the parent's edge (Štěrboholy's first side line is 9.5 m in), so with a gap the
block is free to sit anywhere inside the parent instead of within `tol_m`.

**The paint is not square to the turf.** At Štěrboholy the markings sit 0.7°
off the turf carpet's rectangle: half a metre of drift along a 48 m line. That
is enough to smear a faint blue line flat in a carpet-frame profile, which is
why `diagnose.py` profiles at the *fitted* angle and `_apply_goals` emits the
rectangle at it too. Before, the JSON reported the refined angle beside a
rectangle that was not at it.

Astra Zahradní město (`ASTR1`, `ASTR2`) is futsal only, by the venue's own
note, and no Hanspaulská fixture is played there. It is dropped for the same
reason as Děkanka hala and Slavia hala: this is a football league.

Every venue in the PSMF directory that the league plays on is measured, not
just the ones we play:
41 grounds plus our training pitch, 162 of their 165 edges landing within
0.25 m of a painted line. The three that do not are Hanspaulka's north edge
(the teal kerb, long-standing and correct as measured) and Astra's two east
edges, where the surround outshines the court line by 3x — the documented trap,
not a bad fit. Venues we play no fixture at carry `measure: true`.

`STER1`, `P1` and `P3` are the cross-pitches we have no fixture on. They carry
`measure: true` so a default run still measures them — the numbers are then
already there if the draw moves us — and the page lists them apart from the
season table.

Both grounds number from a landmark, which is what `first_end` records. At
Sterboholy the hall is in the imagery, at the west end, so `first_end: "W"`
follows from the picture. At Prazacka the kabiny are not something the
orthophoto can pick out; they are at the **east** end of the infield, known
from the ground rather than read off the image, so `first_end: "E"` and P1 is
the eastern third. Getting that backwards swaps P1 and P3 and nothing else —
all three measure within 0.1 m of each other — but it is worth having right.

Verified per-venue state as of autumn 2026 is in `data/overrides.json`, each
entry with a `note` saying why it is set that way.

## Output

`out/measurements.json` keeps everything — turf extent, exact sub-metre fits,
capture used, per-edge strengths, lat/lon and bearing. The table and page are
deliberately stripped to venue, size and area; pull detail from the JSON rather
than re-adding columns.
