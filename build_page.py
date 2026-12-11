#!/usr/bin/env python3
"""Build the published report -> docs/ (index.html, img/, data/).

The page used to be our eleven fixtures, rendered server-side. It now carries
every venue in the PSMF directory and every team's fixture list, and picks the
team in the browser. Three things worth knowing before editing:

* Everything renders client-side. Rendering the cards here instead would repeat
  each venue's markup wherever it appears -- once in the league grid, again for
  every team that plays there.
* The page is split three ways. index.html is the shell plus the 39 venue
  records, about 60 kB; the photos are files under docs/img, fetched lazily by
  the browser and cached between visits; the fixtures are docs/data/teams.*.json,
  about a megabyte, fetched once the pitches are on screen. It was one
  self-contained file until that meant 4.6 MB before anything could be shown.
  Both name themselves after a hash of their contents, so a URL changes exactly
  when its content does.
* A consequence: opening docs/index.html over file:// leaves the picker empty,
  because fetch has no origin. Serve it -- `python3 -m http.server -d docs`.
"""
import argparse, hashlib, json, re, shutil, sys
from datetime import date
from pathlib import Path

from pyproj import Transformer

# Deliberately not importing measure_pitches: it pulls in opencv, and a
# results-only rebuild (--no-images) has no pictures to make. The one thing
# needed from it is four lines of arithmetic, repeated here.
TO_WGS = Transformer.from_crs("EPSG:5514", "EPSG:4326", always_xy=True)


def px_to_lonlat(pt, geo):
    return TO_WGS.transform(geo["x0"] + pt[0] * geo["res"],
                            geo["y1"] - pt[1] * geo["res"])


ap = argparse.ArgumentParser()
ap.add_argument("--no-images", action="store_true",
                help="reuse the photos already in docs/img (a results-only rebuild)")
ARGS = ap.parse_args()

ROOT = Path(__file__).parent
ms = json.loads((ROOT / "out/measurements.json").read_text("utf-8"))
ov = json.loads((ROOT / "data/overrides.json").read_text("utf-8"))
venues = json.loads((ROOT / "data/venues.json").read_text("utf-8"))
season_path = ROOT / "data/season.json"
season = json.loads(season_path.read_text("utf-8")) if season_path.exists() else {"teams": []}

IMG_W, IMG_Q = 900, 78        # served as files now, so they can afford to be better
OUT = ROOT / "docs"


def digest(data):
    return hashlib.sha1(data).hexdigest()[:8]


# What the page now being replaced asks for. That is the "previous" file worth
# keeping beside the new one -- not the newest by mtime, which in a fresh CI
# checkout is every committed file at once, so the sort kept an arbitrary one
# (the same stale pair for days) and deleted the file readers actually held.
_live = (OUT / "index.html").read_text("utf-8") if (OUT / "index.html").exists() else ""
LIVE_NAMES = set(re.findall(r"data/((?:teams\.[0-9a-f]{8}\.json)|[hp]-[0-9a-f]{8})", _live))


def write_jpeg(src, code, width=IMG_W, q=IMG_Q):
    """Write one venue photo into docs/img and return its URL.

    The name carries a hash of the file's own contents -- MOTO1.4f2a9c31.jpg --
    so a re-measured pitch gets a new URL and an unchanged one keeps its old
    name and stays in the reader's cache. A `?v=` stamp did the same job less
    well: dated, it expired every photo whenever the date rolled over, and some
    caches ignore the query string entirely.
    """
    if ARGS.no_images:
        found = sorted((OUT / "img").glob(f"{code}.*.jpg"))
        return f"img/{found[0].name}" if found else ""

    import cv2                       # only a full rebuild needs opencv
    img = cv2.imread(str(src))
    if img is None:
        return ""
    h, w = img.shape[:2]
    if w > width:
        img = cv2.resize(img, (width, int(h * width / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])
    if not ok:
        return ""
    data = buf.tobytes()
    name = f"{code}.{digest(data)}.jpg"
    (OUT / "img").mkdir(parents=True, exist_ok=True)
    for stale in list((OUT / "img").glob(f"{code}.*.jpg")) + [OUT / "img" / f"{code}.jpg"]:
        if stale.name != name and stale.exists():
            stale.unlink()          # includes the old un-hashed name
    (OUT / "img" / name).write_bytes(data)
    return f"img/{name}"


# ---------------------------------------------------------------- jerseys
# The league writes jersey colours in Czech words -- "bila, cerna",
# "modro-zluta", "tmave modra" -- so they have to be turned into something a
# swatch can show. Stems, because the compound halves are inflected:
# "modro-bila" is modra + bila.
COLOUR_STEMS = [
    ("bíl", "#F2F2F0"), ("čern", "#1D1D1D"), ("modr", "#2062C4"), ("žlut", "#F2C200"),
    ("červen", "#D32C2C"), ("zelen", "#2E8B3D"), ("oranžov", "#EF7D1A"),
    ("růžov", "#E75AA0"), ("fialov", "#7B4FB5"), ("šed", "#9096A0"),
    ("zlat", "#C9A227"), ("rud", "#B01B1B"), ("vínov", "#7B1E3A"), ("bordó", "#7B1E3A"),
    ("hněd", "#7A5230"), ("tyrkys", "#1FB6B0"), ("limetk", "#A8D420"),
    ("mentol", "#8FE3C4"), ("losos", "#F08A70"), ("pistáci", "#A7C957"),
    ("maskáč", "#6B7A4B"),
]


def _shade(hexstr, factor):
    r, g, b = (int(hexstr[i:i + 2], 16) for i in (1, 3, 5))
    if factor < 1:                                    # tmavě
        r, g, b = (int(v * factor) for v in (r, g, b))
    else:                                             # světle
        m = factor - 1
        r, g, b = (int(v + (255 - v) * m) for v in (r, g, b))
    return f"#{r:02X}{g:02X}{b:02X}"


def colours(text, shirt_only=False):
    """Czech colour wording -> the hex swatches to draw, in the order written.

    The league writes the shirt first and the shorts after a comma -- "bílá,
    černá" is a white shirt over black shorts -- while a hyphen describes one
    two-tone shirt: "bílo-červená". Only the shirt decides whether two sides can
    be told apart, so `shirt_only` stops at the first comma.
    """
    out = []
    parts = re.split(r"[,/]| a ", (text or "").lower())
    for part in (parts[:1] if shirt_only else parts):
        part = part.strip()
        if not part:
            continue
        factor = 1.0
        for word, f in (("tmavě ", 0.62), ("tmavo", 0.62), ("světle ", 1.45)):
            if part.startswith(word):
                part, factor = part[len(word):], f
        for piece in part.split("-"):
            piece = piece.strip()
            hexs = next((h for stem, h in COLOUR_STEMS if piece.startswith(stem)), None)
            if hexs:
                h = _shade(hexs, factor) if factor != 1.0 else hexs
                if h not in out:      # "bílo-zelená, zelená" is two colours, not three
                    out.append(h)
    return out[:3]


def boots(code):
    """Short Czech label, its CSS class, and the venue's own wording."""
    fw = (venues.get(code, {}) or {}).get("footwear") or {}
    lis, ag = fw.get("lisovky", "unknown"), fw.get("ag", "unknown")
    if lis == "allowed":
        label, cls = "lisovky OK", "lisovky"
    elif lis == "forbidden":
        label, cls = ("jen turfy", "turf") if ag == "forbidden" else ("bez lisovek", "no")
    else:
        label, cls = "", ""
    return label, cls, fw.get("text", "")


# --------------------------------------------------------------------- venues
def focal(cand, geo, cx, cy):
    """How to fit one photo into the square box the cards use.

    Returns the `object-position` percentages for a `cover` crop, or None when
    that crop cannot hold the whole measured rectangle -- Aritma's pitch is
    54.9 m long in a frame only 48 m wide, so a square of it has to cut the
    goals off, and the card scales the photo down instead.

    The percentages are not the rectangle's position in the picture: with
    `cover`, p% aligns the image's p% point with the box's, so what is wanted is
    the offset that centres the rectangle in the visible window, `(c - L/2) /
    (dim - L)`. Clamped, that is guaranteed to contain the rectangle whenever it
    fits at all.

    The framing repeats `pitch_crop`'s -- both rectangles, 12 m of padding,
    clipped to the tile. Those 12 m live in two files: change `pad_m` there and
    every card here crops off-centre, quietly.
    """
    pad = 12.0 / geo["res"]
    size = geo.get("size", 4000)
    pts = cand["rect_px"] + cand["play_rect_px"]
    x0 = max(min(p[0] for p in pts) - pad, 0)
    y0 = max(min(p[1] for p in pts) - pad, 0)
    x1 = min(max(p[0] for p in pts) + pad, size)
    y1 = min(max(p[1] for p in pts) + pad, size)
    w, h = x1 - x0, y1 - y0
    side = min(w, h)                      # what a square box shows of it
    play = cand["play_rect_px"]
    if (max(p[0] for p in play) - min(p[0] for p in play) > side
            or max(p[1] for p in play) - min(p[1] for p in play) > side):
        return None
    def pos(c, dim):
        return 50 if dim <= side else round(
            100 * min(max((c - side / 2) / (dim - side), 0), 1))
    return [pos(cx - x0, w), pos(cy - y0, h)]


V = {}
for code, m in ms.items():
    if code.startswith("_"):
        continue
    c = (m.get("candidates") or [None])[0]
    if not c:
        continue
    v = m.get("venue", {})
    label, cls, text = boots(code)
    l, w = round(c["play_l_m"]), round(c["play_w_m"])
    # the centre of the pitch we drew, not of the parent field: on a ground with
    # four of them, that is the difference between finding it and hunting
    pts = c["play_rect_px"]
    cx, cy = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    lon, lat = px_to_lonlat((cx, cy), m["geo"])
    V[code] = {
        "code": code, "venue": v.get("name", code), "l": l, "w": w, "area": l * w,
        "exact": f'{c["play_l_m"]} x {c["play_w_m"]}',
        "kind": c.get("kind", ""), "capture": m.get("geo", {}).get("capture", "?"),
        "boots": label, "bootsClass": cls, "bootsText": text,
        "lat": round(lat, 6), "lon": round(lon, 6),
        "addr": (venues.get(code, {}) or {}).get("address", ""),
        "note": (ov.get(code) or {}).get("note", ""),
        "img": write_jpeg(ROOT / f"out/{code}_pitch1.png", code),
        "fp": focal(c, m["geo"], cx, cy),
    }
    if v.get("training"):
        V.pop(code)          # measured for our own comparison, not a PSMF ground

play = V
smallest = min(play.values(), key=lambda x: x["area"])
largest = max(play.values(), key=lambda x: x["area"])

def family_of(comp):
    """'2026-superveteranska-liga-podzim' -> 'superveteranska-liga'."""
    return comp.split("-", 1)[1].rsplit("-", 1)[0] if comp else ""


# -------------------------------------------------------------------- careers
# psmf.cz keeps no description of a team: no founding date, no history, nothing
# on the page but the season you are looking at. The one biography the league
# does keep is data/archive -- which division every slug was in, every season --
# so the page writes the paragraph out of that. It costs no requests: the
# archive was built for finding teams in the first place.
ARCHIVE = ROOT / "data/archive"
seen_seasons: dict[str, list[str]] = {}
where: dict[str, dict] = {}
for src in sorted(ARCHIVE.glob("*.json")):
    where[src.stem] = json.loads(src.read_text("utf-8"))
    seen_seasons.setdefault(family_of(src.stem), []).append(src.stem)
for f in seen_seasons:
    seen_seasons[f].sort(key=lambda x: (int(x[:4]), x.endswith("podzim")), reverse=True)

CAREER_GAP = 4          # seasons out before we call it a different team, as in the scraper

# Where everyone finished, division by division, from scrape_tables.py. The team
# pages never carry a table; this is the only record of a placing.
TABLES = ROOT / "data/tables"
standings = {p.stem: json.loads(p.read_text("utf-8")) for p in TABLES.glob("*.json")}
# The season being played is read daily for the group table on the page, but it
# is not a finish: a career that counted it would call a team's mid-December
# fourth place the best season it ever had.
CURRENT = set(season.get("competitions") or [season.get("season", "")])
current_tables = {k: standings.pop(k) for k in list(standings) if k in CURRENT}


def season_code(s):
    """'2010-hanspaulska-liga-podzim' -> 'p2010'. Three characters saved 45 kB."""
    return ("p" if s.endswith("podzim") else "j") + s[:4]


def career(slug, comp):
    """Every season this team appears in, newest first, stopping at a real gap."""
    order = seen_seasons.get(family_of(comp), [])
    present = [x for x in order if slug in where[x]]
    if not present:
        return []
    out, missed = [], 0
    for x in order[order.index(present[0]):]:
        if slug in where[x]:
            out.append((x, where[x][slug]))
            missed = 0
        else:
            missed += 1
            if missed >= CAREER_GAP:
                break
    return out


def hi_now(c):
    """The level of the season being played."""
    m = re.match(r"(\d+)", c[0][1])
    return int(m.group(1)) if m else 0


def placings(slug, comp):
    """[season code, league, place, out of] for every season with a table.

    A season not yet played has a table too -- everyone on nought -- so a place
    only counts once somebody has kicked a ball.
    """
    out = []
    for season, div in career(slug, comp):
        for row in standings.get(season, {}).get(div, []):
            if row[1] == slug and int(row[2]) > 0:
                out.append([season_code(season), int(re.match(r"(\d+)", div).group(1)),
                            row[0], len(standings[season][div])])
    return out


def line(slug, comp):
    """Every season, oldest first: where they played and how it finished.

    [code, division, place, out of, played, W, D, L, "gf:ga", points], with the
    place 0 where no table has been read or none was played. The chart's line is
    drawn from the division, which is always known; the dots and the readout
    come from the rest, which is not.
    """
    out = []
    for season, div in reversed(career(slug, comp)):
        rec = [season_code(season), div, 0, 0]
        for row in standings.get(season, {}).get(div, []):
            if row[1] == slug and int(row[2]) > 0:
                rec = [season_code(season), div, row[0],
                       len(standings[season][div])] + row[2:8]
        out.append(rec)
    return out


def bio(slug, comp):
    """What can be said about a team without asking psmf.cz anything."""
    c = career(slug, comp)
    if not c:
        return None
    order = seen_seasons[family_of(comp)]
    lvl = {}
    for x, div in c:
        m = re.match(r"(\d+)", div)
        if m:
            lvl.setdefault(int(m.group(1)), x)      # newest season at that level
    if not lvl:
        return None
    hi, lo = min(lvl), max(lvl)
    out = {"n": len(c), "od": season_code(c[-1][0])}
    if len(c) > 1:
        was = re.match(r"(\d+)", c[1][1])
        if was and int(was.group(1)) != hi_now(c):
            # With the season it was in: the one before need not be last
            # spring or last autumn, and "než loni" said so of a jaro.
            out["pv"] = [int(was.group(1)), season_code(c[1][0])]
    # How high they got, judged by the league first and the place within it
    # second: fourth in the 6th is a better season than third in the 7th, and
    # ranking on the place alone said otherwise. Where no table has been read
    # the sentence falls back to naming the league and nothing else.
    got = placings(slug, comp)
    if got:
        best = min(got, key=lambda g: (g[1], g[2]))
        worst = max(got, key=lambda g: (g[1], g[2]))
        out["top"] = best[1:] + best[:1]
        out["bot"] = worst[1:] + worst[:1]
        # First in the 1st league is the whole competition, not a group, and
        # was being counted as just another group won.
        champ = [g for g in got if g[2] == 1 and g[1] == 1]
        if champ:
            out["ch"] = [len(champ), champ[0][0]]
        won = [g for g in got if g[2] == 1 and g[1] != 1]
        if won:
            out["won"] = [len(won), won[0][0]]
    else:
        out["hi"] = [hi, season_code(lvl[hi])]
        if lo != hi:
            out["lo"] = [lo, season_code(lvl[lo])]
    # The archive starts in 2007. A team already in it then has been here longer
    # than we can say, and "since 2007" would be a guess. Both of these are
    # written only when true: false is twelve bytes nine hundred times over.
    if c[-1][0] == order[-1]:
        out["cap"] = 1
    else:
        # A side that first shows up above the bottom league did not start
        # there: in the main league everyone new comes in at the 8th, so this
        # is a club under a new name (AVE Cars top of the 1st in its "first"
        # season, where Hoverla Žák had been). Said as likely, not as fact.
        first = re.match(r"(\d+)", c[-1][1])
        if (family_of(comp) == "hanspaulska-liga" and first
                and int(first.group(1)) < 8):
            out["rn"] = int(first.group(1))
        # Same name, longer ago than the career reaches: a return after a
        # long gap. Not the same team for the numbers, but it was here.
        older = [x for x in order[order.index(c[-1][0]) + 1:] if slug in where[x]]
        if older:
            out["ea"] = season_code(older[-1])
    if order.index(c[-1][0]) - order.index(c[0][0]) + 1 != len(c):
        out["gap"] = 1
    return out


# ---------------------------------------------------------------------- teams
# Division names repeat across competitions -- there is a 3-B in three of them --
# so the label carries the competition. The main league keeps a bare division,
# which is what people call it and what already-shared links contain.
COMP_TAG = (("superveteranska", "Super"), ("ultraveteranska", "Ultra"),
            ("veteranska", "Vet"))


def div_label(comp, division):
    for key, tag in COMP_TAG:
        if key in (comp or ""):
            return f"{tag} {division.upper()}"
    return division.upper()


def kickoff(f):
    """(year, month, day, time) from "Čt 17.9.26" and "20:30", for ordering."""
    d, m, y = (int(n) for n in re.findall(r"\d+", f["date"])[:3])
    return y, m, d, f["time"].zfill(5)


teams = []
for t in season.get("teams", []):
    # In date order. psmf.cz lists the played matches newest first and the
    # rest after them, so the table read 4, 3, 2, 1, 5, 6... Date rather than
    # round, so a postponed match sits where it is actually played. In place,
    # because the history pass below pairs these with `fx` by position.
    t["fixtures"].sort(key=kickoff)
    fx = [{"r": f["round"], "d": f["date"], "t": f["time"], "c": f["venue_code"],
           "o": f["opponent"], "h": f["home"], "s": f.get("score", ""),
           "of": bool(f.get("official")), **({"k": 1} if f.get("forfeit") else {})}
          for f in t["fixtures"]]
    if fx:
        teams.append({"name": t["name"], "sl": t.get("slug", ""),
                      "u": t.get("url", ""),
                      "div": div_label(t.get("comp"), t["division"]), "fx": fx,
                      "bio": bio(t.get("slug", ""), t.get("comp", "")),
                      "kit": t.get("colours", ""),
                      "sw": colours(t.get("colours", "")),               # badge
                      "sh": colours(t.get("colours", ""), True)})        # shirt
teams.sort(key=lambda t: (t["name"].lower(), t["div"]))

# No team is selected on load. The page is for the league, so it opens on the
# whole directory rather than on whoever built it.
# Venues stay in the page: 39 short records, and the grid is the first thing a
# reader sees. The teams are a megabyte and nobody needs them until they pick
# one, so they are fetched after the first paint.
(OUT / "data").mkdir(parents=True, exist_ok=True)


def publish(stem, payload):
    """Write docs/data/<stem>.<hash>.json and return its filename.

    Keeps the previous file as well as the current one. GitHub Pages serves
    index.html with a short cache, so for a few minutes after a build someone
    can still be holding the old page -- which asks for the old name. One spare
    file turns a 404 into a hit; older ones are no use to anybody.
    """
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    name = f"{stem}.{digest(data)}.json"
    (OUT / "data" / name).write_bytes(data)
    # An unchanged build keeps what is there: pruning the spare then would make
    # a commit of nothing but a deletion on every run with no new results.
    for stale in [] if name in LIVE_NAMES else (OUT / "data").glob(f"{stem}.*.json"):
        if stale.name != name and stale.name not in LIVE_NAMES:
            stale.unlink()
    return name


# -------------------------------------------------------------------- history
# What happened last time these two met, from data/hist -- one file per team,
# every season it has played, with the referee's write-up for each match.
#
# Two pieces go to the browser. The balance itself (3 numbers) rides in the
# fixture, so the chips are there the moment the table is: they are what a
# reader looks at. The matches behind them are a file per team, fetched only
# when a chip is opened, because the whole league's write-ups are 30 MB and
# nobody reads more than one team's.
HIST_SRC = ROOT / "data/hist"
HIST_DIR = ""
with_squad = []                           # the teams whose players are named


# Anyone who has asked not to be named. The page publishes amateurs' names, so
# it has to be able to stop: this is the mechanism behind that promise, and it
# runs at build time so a refresh cannot bring somebody back.
OPT_OUT, OPT_OUT_TEAMS = set(), set()
_opt = ROOT / "data/opt-out.json"
if _opt.exists():
    _o = json.loads(_opt.read_text("utf-8"))
    OPT_OUT = set(_o.get("players", []))
    OPT_OUT_TEAMS = set(_o.get("teams", []))


def squad(matches, comp):
    """Sixteen years of a team, season by season, when the line-ups were kept.

    Kept per season rather than added up, so the page can be asked for a range:
    a career total is a poor answer to "who plays now" when the team is on its
    fourth generation. The browser does the adding, which means one shape of
    data serves every filter.
    """
    played = [m for m in matches if m.get("score") and m.get("line") is not None]
    if len(played) < 5:
        return None
    names: dict[str, int] = {}
    rows: dict[tuple, list] = {}          # (season, player) -> counts
    rec: dict[str, list] = {}             # season -> n, W, D, L, gf, ga
    best: dict[str, list] = {}            # season -> the win with the widest margin
    worst: dict[str, list] = {}
    for m in sorted(played, key=lambda m: m["date"] or ""):
        c = season_code(m["season"])
        f, a = m["gf"], m["ga"]
        r = rec.setdefault(c, [0, 0, 0, 0, 0, 0])
        r[0] += 1
        r[1 if f > a else 2 if f == a else 3] += 1
        r[4] += f
        r[5] += a
        here = [f, a, m["opponent"]]
        if c not in best or f - a > best[c][0] - best[c][1]:
            best[c] = here
        if c not in worst or f - a < worst[c][0] - worst[c][1]:
            worst[c] = here
        for pl in m["line"]:
            if pl["n"] in OPT_OUT:
                continue
            i = names.setdefault(pl["n"], len(names))
            row = rows.setdefault((c, i), [i, 0, 0, 0, 0, 0])
            row[1] += 1
            row[3] += bool(pl.get("best"))
            # The name before the dash is the keeper. Outfield players stand in
            # often enough that this is a count, not a label on a person.
            row[4] += bool(pl.get("gk"))
            row[5] += bool(pl.get("cap"))
        for g in m.get("goals", []):
            if g["n"] in OPT_OUT:
                continue
            i = names.setdefault(g["n"], len(names))
            rows.setdefault((c, i), [i, 0, 0, 0, 0, 0])[2] += len(g["m"])

    by: dict[str, list] = {}
    for (c, _), row in sorted(rows.items()):
        by.setdefault(c, []).append(row)
    return {
        "nm": [n for n, _ in sorted(names.items(), key=lambda kv: kv[1])],
        # season -> [[player, matches, goals, man of the match, in goal, captain]]
        "by": by, "rc": rec, "bg": best, "bd": worst,
        "ss": sorted(rec, key=lambda c: (c[1:], c[0] == "p")),
    }


if HIST_SRC.exists():
    # Opponents are named in a fixture, not linked, so the name is what keys
    # everything below. Within one competition they are unique -- checked here
    # rather than assumed, because a collision would silently attach one team's
    # history to another's row.
    by_name = {}
    for t in season.get("teams", []):
        key = (family_of(t.get("comp")), t["name"])
        assert key not in by_name, f"two teams named {key}"
        by_name[key] = t["slug"]

    # `teams` is sorted by name and drops anyone with no fixtures, so it cannot
    # be walked alongside season["teams"]; the slug is what joins them.
    rec_by_slug = {r["sl"]: r for r in teams if r["sl"]}
    files, met = {}, 0
    for t in season.get("teams", []):
        rec = rec_by_slug.get(t["slug"])
        if rec is None:
            continue
        fam = family_of(t.get("comp"))
        src = HIST_SRC / fam / f"{t['slug']}.json"
        # No meetings on file still leaves a career worth drawing -- and the
        # seasons whose tables the Tabulka tab can go back to.
        hist = (json.loads(src.read_text("utf-8")) if src.exists()
                else {"matches": []})
        sq = (squad(hist["matches"], t.get("comp"))
              if hist.get("detail") and t["slug"] not in OPT_OUT_TEAMS else None)
        past = {}
        for m in hist["matches"]:
            # The season being played is not history: its own fixtures would
            # otherwise come back as a previous meeting on their own row.
            if m.get("score") and m["season"] != t.get("comp"):
                past.setdefault(m["opp_slug"], []).append(m)
        out = {}
        for fx, f in zip(t["fixtures"], rec["fx"]):
            ms = past.get(by_name.get((fam, fx["opponent"]), ""), [])
            if not ms:
                continue
            w = sum(1 for m in ms if m["res"] == "W")
            d = sum(1 for m in ms if m["res"] == "D")
            f["hh"] = [w, d, len(ms) - w - d]
            out[fx["opponent"]] = [
                {"d": m["date"], "l": m["label"], "v": m["venue"], "h": m["home"],
                 "s": m["score"], "hf": m["half"], "r": m["res"],
                 "ref": m["referee"], "w": m["report"]} for m in ms]
        cr = line(t["slug"], t.get("comp", ""))
        if out or sq or len(cr) > 1:
            body = {"t": t["name"], "o": out}
            if len(cr) > 1:
                body["cr"] = cr
            if sq:
                # It rides in the same file as the head-to-heads, fetched on the
                # same request, because a team that has one usually has both --
                # and one file per team is already the shape that scales.
                body["sq"] = sq
                rec["sq"] = 1
                with_squad.append(t["name"])
            files[t["slug"]] = json.dumps(body, ensure_ascii=False,
                                          separators=(",", ":")).encode()
            met += len(out)

    if files:
        # The directory is named after everything in it, for the same reason the
        # other files are: the page asks for a URL that changes when and only
        # when its contents do. The previous one stays for the reader still
        # holding the previous index.html.
        HIST_DIR = "h-" + digest(b"".join(files[k] for k in sorted(files)))
        room = OUT / "data" / HIST_DIR
        room.mkdir(parents=True, exist_ok=True)
        for slug, payload in files.items():
            (room / f"{slug}.json").write_bytes(payload)
        for stale in [] if HIST_DIR in LIVE_NAMES else (OUT / "data").glob("h-*"):
            if stale.name not in (HIST_DIR, *LIVE_NAMES) and stale.is_dir():
                shutil.rmtree(stale)
        print(f"   {len(files)} teams carry a head-to-head, {met} pairings, "
              f"{sum(len(v) for v in files.values())/1e6:.1f} MB", file=sys.stderr)


# Who goes up and who goes down, per competition and level, from the Propozice
# for podzim 2026 (psmf.cz/vyveska/propozice-*). Places, not counts: SVL's top
# league relegates only 11th, UVL's 9th and 10th of ten. `t` is the number of
# third-placed teams across the level that also go up, ranked on points, goal
# difference and goals -- head-to-head cannot compare teams that never met.
# Check this every season: the table changes with the number of entries.
ZONES = {
    "hanspaulska": {1: ([], [11, 12]), 2: ([1], [11, 12]), 3: ([1], [10, 11, 12]),
                    4: ([1, 2], [10, 11, 12]), 5: ([1, 2], [10, 11, 12]),
                    6: ([1, 2], [10, 11, 12], 3), 7: ([1, 2, 3], [10, 11, 12]),
                    8: ([1, 2], [], 8)},
    "veteranska": {1: ([], [11, 12]), 2: ([1], [11, 12]), 3: ([1], [11, 12]),
                   4: ([1, 2], [], 2)},
    "superveteranska": {1: ([], [11]), 2: ([1], [10, 11, 12]), 3: ([1, 2], [])},
    "ultraveteranska": {1: ([], [9, 10]), 2: ([1], [])},
}


def zone_key(comp):
    for key in ("superveteranska", "ultraveteranska", "veteranska", "hanspaulska"):
        if key in (comp or ""):
            return key
    return ""


# Every group's table as psmf.cz orders it, by the label the teams carry. The
# browser adds what is still to play from the fixtures it already has.
name_of = {(t.get("comp"), t["slug"]): t["name"] for t in season.get("teams", [])}
groups = {}
for comp, divs in current_tables.items():
    rules = ZONES.get(zone_key(comp), {})
    for div, rows in divs.items():
        if not any(int(r[2]) for r in rows):
            continue                              # nobody has played yet
        lvl = int(re.match(r"(\d+)", div).group(1))
        z = rules.get(lvl, ([], []))
        g = {"r": [[name_of.get((comp, r[1]), r[1]), int(r[2]), int(r[3]), int(r[4]),
                    int(r[5]), *map(int, r[6].split(":")), int(r[7])] for r in rows],
             "up": z[0], "dn": z[1]}
        if len(z) > 2:
            g["t3"] = z[2]
        groups[div_label(comp, div)] = g
# Where each group's third stands among all the thirds of its level, for the
# levels that send the best of them up.
for comp, divs in current_tables.items():
    rules = ZONES.get(zone_key(comp), {})
    for lvl, z in rules.items():
        if len(z) < 3:
            continue
        thirds = []
        for div in divs:
            g = groups.get(div_label(comp, div))
            if g and div.startswith(f"{lvl}-") and len(g["r"]) >= 3:
                r = g["r"][2]
                thirds.append((r[7], r[5] - r[6], r[5], div_label(comp, div)))
        thirds.sort(key=lambda x: x[:3], reverse=True)
        for i, x in enumerate(thirds, 1):
            groups[x[3]]["t3r"] = [i, len(thirds)]

# ---------------------------------------------------------------- past tables
# Every finished season's groups, one file per competition and season, fetched
# only when a reader picks that season on the Tabulka tab. The zones are
# today's Propozice applied backwards -- they have barely moved -- and beside
# them goes what actually happened: the division each side played the next
# season. Sides decline promotion, fold, or are moved for reasons no table
# shows, so the column is the record and the stripe only the rule.
PAST_DIR = ""
names = {}
for t in season.get("teams", []):
    names.setdefault(t["slug"], t["name"])
if HIST_SRC.exists():
    for src in HIST_SRC.glob("*/*.json"):
        h = json.loads(src.read_text("utf-8"))
        names.setdefault(h["slug"], h.get("team") or h["slug"])
        for m in h["matches"]:
            if m.get("opp_slug") and m.get("opponent"):
                names.setdefault(m["opp_slug"], m["opponent"])


def next_div(season_stem, slug):
    """Where this side played the following season: a division, '' for nowhere,
    None when that season has not been drawn yet."""
    order = seen_seasons[family_of(season_stem)]
    i = order.index(season_stem)
    if i == 0:
        return None
    return where[order[i - 1]].get(slug, "")


def split_row(r):
    """(slug, name or None, [P, W, D, L, 'gf:ga', pts]) from a stored row.

    [place, slug, six numbers] as first stored, with the name appended since
    names were kept -- and three old rows of a side called "666" that took
    its name for a number, which carry it at r[2]."""
    if ":" in str(r[6]):
        return r[1], (r[8] if len(r) > 8 else None), r[2:8]
    return r[1], None, r[3:9]


past_files = {}
for stem, divs in standings.items():
    rules = ZONES.get(zone_key(stem), {})
    out = {}
    for div, rows in divs.items():
        parts = [split_row(r) for r in rows]
        if not any(int(n[0]) for _, _, n in parts):
            continue                  # jaro 2020: every group nought, no table
        rows_out = []
        for slug, nm, num in parts:
            gf, ga = map(int, num[4].split(":"))
            rows_out.append([slug, nm or names.get(slug) or slug, int(num[0]), int(num[1]),
                             int(num[2]), int(num[3]), gf, ga, int(num[5]),
                             next_div(stem, slug)])
        out[div] = rows_out
    if out:
        z = {lvl: list(v) for lvl, v in rules.items()}
        past_files[stem] = json.dumps({"g": out, "z": z}, ensure_ascii=False,
                                      separators=(",", ":")).encode()
if past_files:
    PAST_DIR = "p-" + digest(b"".join(past_files[k] for k in sorted(past_files)))
    room = OUT / "data" / PAST_DIR
    room.mkdir(parents=True, exist_ok=True)
    for stem, payload in past_files.items():
        (room / f"{stem}.json").write_bytes(payload)
    for stale in [] if PAST_DIR in LIVE_NAMES else (OUT / "data").glob("p-*"):
        if stale.name not in (PAST_DIR, *LIVE_NAMES) and stale.is_dir():
            shutil.rmtree(stale)
    print(f"   {len(past_files)} past seasons of tables, "
          f"{sum(len(v) for v in past_files.values())/1e6:.1f} MB", file=sys.stderr)

# Written last: the history pass above hangs a balance on the fixtures that
# have one, and that has to be in the file the browser fetches.
TEAMS_FILE = publish("teams", {"teams": teams, "groups": groups})

blob = json.dumps({"venues": V}, ensure_ascii=False,
                  separators=(",", ":")).replace("<", "\\u003c")

# Applied before the page paints, so a stored choice does not arrive as a flash
# of the other theme. Kept apart from the main script, which runs at the end.
EARLY_JS = """
try {
  var t = localStorage.getItem('psmf-theme');
  if (t === 'light' || t === 'dark') document.documentElement.setAttribute('data-theme', t);
} catch (e) { }
"""

CSS = """
:root {
  --ground:#F6F7F3; --surface:#FFFFFF; --sunk:#EDEFE8;
  --ink:#161A15; --muted:#5B655A; --faint:#8B948A;
  --rule:#DDE1D7; --accent:#8A6A00; --mark:#E0B400;
  --home:#2F6B4F; --away:#7A4A2C;
  --shadow:0 1px 2px rgba(20,26,18,.05),0 8px 24px -16px rgba(20,26,18,.28);
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --ground:#0F120E; --surface:#171B15; --sunk:#1E231C;
    --ink:#E9EDE5; --muted:#9AA396; --faint:#6E776C;
    --rule:#2A3027; --accent:#E9C34A; --mark:#F2CE55;
    --home:#7BC49B; --away:#DDA277;
    --shadow:0 1px 2px rgba(0,0,0,.4),0 10px 28px -18px rgba(0,0,0,.8);
  }
}
:root[data-theme="dark"] {
  --ground:#0F120E; --surface:#171B15; --sunk:#1E231C;
  --ink:#E9EDE5; --muted:#9AA396; --faint:#6E776C;
  --rule:#2A3027; --accent:#E9C34A; --mark:#F2CE55;
  --home:#7BC49B; --away:#DDA277;
  --shadow:0 1px 2px rgba(0,0,0,.4),0 10px 28px -18px rgba(0,0,0,.8);
}
* { box-sizing:border-box; }
body {
  margin:0; background:var(--ground); color:var(--ink);
  font:400 16px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  -webkit-font-smoothing:antialiased;
}
.wrap { max-width:1440px; margin:0 auto; padding:clamp(28px,5vw,64px) clamp(18px,4vw,36px) 96px; }
.eyebrow {
  font:600 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  letter-spacing:.18em; text-transform:uppercase; color:var(--accent); margin:0 0 14px;
}
h1 { font-size:clamp(30px,5vw,46px); line-height:1.06; letter-spacing:-.022em;
  font-weight:680; margin:0 0 14px; text-wrap:balance; }
.lede { max-width:64ch; color:var(--muted); font-size:17px; margin:0 0 8px; }
.rule { height:1px; background:var(--rule); margin:34px 0 28px; border:0; }
.stats { display:grid; gap:14px; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); margin-bottom:8px; }
.stat { background:var(--surface); border:1px solid var(--rule); border-radius:3px; padding:16px 18px; }
/* A balance is one number, not three: "112-28-161" broken across two lines
   reads as two different figures. It shrinks to fit instead. */
.stat b { display:block; font:600 26px/1.1 ui-monospace,SFMono-Regular,Menlo,monospace;
  font-variant-numeric:tabular-nums; letter-spacing:-.02em; white-space:nowrap; }
.stat b.long { font-size:clamp(17px, 4.4vw, 22px); }
.stat span { display:block; margin-top:6px; font-size:12px; letter-spacing:.08em;
  text-transform:uppercase; color:var(--faint); }
h2 { font-size:13px; letter-spacing:.14em; text-transform:uppercase; color:var(--faint);
  font-weight:600; margin:0 0 16px; }
.pick { background:var(--surface); border:1px solid var(--rule); border-radius:3px;
  padding:18px 20px; display:flex; gap:14px; align-items:center; flex-wrap:wrap;
  box-shadow:var(--shadow); }
.pick label { font:600 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  letter-spacing:.14em; text-transform:uppercase; color:var(--faint); }
.pick input { flex:1 1 260px; min-width:0; font:inherit; font-size:16px; padding:9px 12px;
  color:var(--ink); background:var(--ground); border:1px solid var(--rule); border-radius:3px; }
.pick input:focus-visible { outline:2px solid var(--accent); outline-offset:1px; }
.pick input:disabled { opacity:.6; cursor:progress; }
.pick .who { font-size:13px; color:var(--faint); }
.combo { position:relative; flex:1 1 260px; min-width:0; }
.combo input { width:100%; padding-right:38px; }
.clear { position:absolute; right:6px; top:50%; transform:translateY(-50%);
  width:26px; height:26px; display:grid; place-items:center; padding:0;
  border:0; border-radius:3px; background:none; color:var(--faint);
  font:400 20px/1 system-ui,sans-serif; cursor:pointer; }
.clear:hover { background:var(--sunk); color:var(--ink); }
.clear[hidden] { display:none; }
.top { display:flex; justify-content:space-between; align-items:flex-start; gap:16px; }
.theme { font:600 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace; letter-spacing:.1em;
  text-transform:uppercase; color:var(--muted); background:var(--surface);
  border:1px solid var(--rule); border-radius:3px; padding:8px 11px; cursor:pointer;
  white-space:nowrap; flex:none; }
.theme:hover { color:var(--ink); border-color:var(--muted); }
.h2row { display:flex; justify-content:space-between; align-items:center; gap:16px;
  flex-wrap:wrap; margin-bottom:16px; }
.h2row h2 { margin:0; }
.ics { font:600 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace; letter-spacing:.08em;
  text-transform:uppercase; color:var(--muted); background:var(--surface);
  border:1px solid var(--rule); border-radius:3px; padding:8px 11px; cursor:pointer;
  white-space:nowrap; flex:none; }
.ics:hover { color:var(--ink); border-color:var(--muted); }
a.ics { text-decoration:none; }
.btns { display:flex; gap:8px; flex-wrap:wrap; }
.sugg { position:absolute; z-index:20; left:0; right:0; top:calc(100% + 4px);
  max-height:320px; overflow-y:auto; background:var(--surface);
  border:1px solid var(--rule); border-radius:3px; box-shadow:var(--shadow); padding:4px; }
.sugg[hidden] { display:none; }
.sugg button { display:block; width:100%; text-align:left; font:inherit; font-size:15px;
  padding:7px 10px; border:0; border-radius:2px; background:none; color:var(--ink); cursor:pointer; }
.sugg button:hover, .sugg button[aria-selected="true"] { background:var(--sunk); }
.sugg button span { color:var(--faint); font-size:13px; margin-left:6px; }
.sugg .none { padding:8px 10px; color:var(--faint); font-size:14px; }
.scroll { overflow-x:auto; border:1px solid var(--rule); border-radius:3px; background:var(--surface); }
table { border-collapse:collapse; width:100%; min-width:580px; font-size:14.5px; }
th { text-align:left; font:600 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  letter-spacing:.12em; text-transform:uppercase; color:var(--faint);
  padding:13px 14px; border-bottom:1px solid var(--rule); white-space:nowrap; }
td { padding:11px 12px; border-bottom:1px solid var(--rule); vertical-align:middle; }
tbody tr:last-child td { border-bottom:0; }
tbody tr:hover { background:var(--sunk); }
.num, .dim { font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
  font-variant-numeric:tabular-nums; text-align:right; white-space:nowrap; }
.dim { text-align:left; font-weight:600; }
.date { white-space:nowrap; }
/* The kick-off under the date rather than beside it: two short lines instead of
   one long one, and the column stops being the widest thing in the table. */
.date .t { display:block; color:var(--faint); font-size:13px; margin-top:2px; }
/* max-content so the table asks for the width that keeps each cell on one
   line, max-width so it still folds rather than overflow when the screen is a
   phone and the column cannot have it. */
.cell { display:flex; align-items:center; flex-wrap:wrap; gap:4px 8px;
  width:max-content; max-width:100%; }
.cell .kit, .cell .clash, .cell .h2h, .cell .more, .cell .pin.lead { margin:0; }
/* The pin belongs to the name, not beside it: as its own flex item it was the
   thing that fitted when the name did not, and sat alone on a line above it. */
.gname { display:inline-flex; align-items:center; gap:2px; white-space:nowrap; }
.oname { min-width:0; }
/* On a phone the table is scrolled sideways whatever we do, so width is worth
   more than a tidy single line: the cells fold again and the padding comes
   down, which is the difference between reaching the ground column and not. */
@media (max-width:640px) {
  th { padding:11px 9px; }
  td { padding:10px 9px; }
  .cell { width:auto; }
  /* The cell folds, but never inside a name: "Orange / Predators B" over two
     ragged lines was the thing that looked broken, not the shirt and the
     balance sitting on a line of their own underneath it. */
  .oname, .gname { white-space:nowrap; }
  /* Both cells break the same way every row: the name, then the badges under
     it. Most rows fold there anyway -- only the short names fit beside their
     shirt -- and a column that folds only sometimes reads worse than one that
     always does. */
  .oname, .ground .gname { flex:1 0 100%; }
}
code { font:600 11.5px/1 ui-monospace,SFMono-Regular,Menlo,monospace; color:var(--muted);
  background:var(--sunk); padding:2px 5px; border-radius:2px; }
/* Stretch, not start: with the photos all one shape the only thing left making
   a row ragged is how much text a card carries, and a card is happier with a
   little space under its last line than the row is with a step in it. */
.grid { display:grid; gap:20px; grid-template-columns:repeat(auto-fill,minmax(300px,1fr)); }
.card { background:var(--surface); border:1px solid var(--rule); border-radius:3px;
  overflow:hidden; box-shadow:var(--shadow); display:flex; flex-direction:column; }
/* One box for every photo. Left to themselves they run from 1.6:1 to 0.6:1 --
   a pitch is as tall as it is aimed -- and a row of cards had Aritma at three
   times Meteor's height. Cropped rather than letterboxed, around the measured
   rectangle rather than the middle: at Hrabákova the pitch is the top third of
   a parent field, and centring would frame the two we do not play on. */
.card figure { margin:0; background:var(--sunk); border-bottom:1px solid var(--rule);
  aspect-ratio:1/1; min-height:0; }
.card img { display:block; width:100%; height:100%; object-fit:cover; }
/* Aritma's pitch is longer than its photo is wide, so a square of it cannot
   contain the goals. That one is scaled down to fit rather than cropped: the
   whole pitch is the thing the card is for. */
.card img.whole { object-fit:contain; }
.card .body { padding:16px 18px 18px; display:flex; flex-direction:column; gap:9px; }
.ch { display:flex; justify-content:space-between; align-items:baseline; gap:10px; flex-wrap:wrap; }
.ch h3 { margin:0; font-size:15.5px; font-weight:640; letter-spacing:-.01em;
  display:flex; align-items:center; gap:7px; }
.ch h3 .pin { margin:0; }
.ch .d { margin:0; font:600 15px/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  font-variant-numeric:tabular-nums; color:var(--accent); white-space:nowrap; }
.bar { position:relative; height:20px; background:var(--sunk); border-radius:2px;
  display:flex; align-items:center; }
.bar i { position:absolute; inset:0 auto 0 0; background:var(--mark); opacity:.42; border-radius:2px; }
.bar span { position:relative; margin-left:8px; font:600 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  font-variant-numeric:tabular-nums; color:var(--ink); }
.fx { margin:4px 0 0; font-size:12.5px; color:var(--muted); }
.nt { margin:2px 0 0; font-size:12px; line-height:1.45; color:var(--faint); }
.bio { margin:-6px 0 16px; font-size:13.5px; line-height:1.55; color:var(--muted);
  max-width:78ch; }
/* Wide rather than shrunk: at 430px the whole thing scaled to about 0.6, the
   labels with it, and there is now a place beside every dot to keep legible. It
   scrolls sideways as the tables do -- but without their frame, which would box
   in a drawing that already has its own edges. */
.crscroll { overflow-x:auto; }
.career { width:100%; min-width:620px; height:auto; display:block; margin:8px 0 4px; }
.career .mono { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; }
/* Painted into the chart, not beside it: stroked in the page's own background
   so a label crossing the line is still readable and the line is not cut.
   The size is in user units, which the viewBox scales down with everything
   else -- so on a phone, where the chart renders at about 0.6, it has to be
   set larger to come out the same. */
.career .lab { font-size:11px; paint-order:stroke; stroke:var(--ground);
  stroke-width:3px; stroke-linejoin:round; }
.career .pl { font-size:8px; fill:var(--muted); stroke-width:2.5px; }
.legend { display:flex; gap:14px; flex-wrap:wrap; font-size:12px; color:var(--faint);
  margin:0 0 2px; }
.legend i { display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:5px; }
.priv { margin:14px 0 0; max-width:78ch; }
.priv b { color:var(--muted); font-weight:640; }
/* Same width as the drawing it holds, not the scroll box it sits in: without
   the min-width it takes the container's 394px on a phone while the chart
   overflows to 620, and the tooltip gets clamped to the wrong edge. */
.crwrap { position:relative; min-width:620px; }
.crtip { position:absolute; z-index:2; pointer-events:none; white-space:nowrap;
  background:var(--surface); color:var(--ink); border:1px solid var(--rule);
  border-radius:3px; box-shadow:var(--shadow); padding:5px 9px;
  font:600 12px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;
  font-variant-numeric:tabular-nums; }
.crtip[hidden] { display:none; }
/* On a phone the row is nearly as wide as the screen, so let it fold. */
@media (max-width:640px) {
  .crtip { white-space:normal; max-width:min(300px, 82vw); }
}
.career .hit { cursor:pointer; }
/* Only inside the career block. Three dense things stacked -- chart, cards,
   squad -- and at the spacing the rest of the page uses they read as one wall.
   Scoped to #past so the team's own summary cards keep their own rhythm. */
#past .stats { margin:32px 0 10px; }
.sqpick { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin:0 0 10px;
  font:600 11px/1
  ui-monospace,SFMono-Regular,Menlo,monospace; letter-spacing:.12em;
  text-transform:uppercase; color:var(--faint); }
.sqpick select { font:inherit; letter-spacing:0; text-transform:none; font-size:13px;
  color:var(--ink); background:var(--surface); border:1px solid var(--rule);
  border-radius:3px; padding:5px 8px; }
.sqpick i { font-style:normal; color:var(--faint); }
.career .out { opacity:.22; }
.sortby { font:inherit; color:inherit; letter-spacing:inherit; text-transform:inherit;
  background:none; border:0; padding:0; cursor:pointer; white-space:nowrap; }
.sortby:hover { color:var(--ink); }
.span { font:inherit; color:inherit; background:none; border:0; padding:0; cursor:pointer;
  white-space:nowrap; border-bottom:1px solid transparent; }
.span:hover { color:var(--accent); border-bottom-color:currentColor; }
.sortby[aria-sort] { color:var(--ink); }
#past .bio { margin:26px 0 12px; }
.boots { font:600 10.5px/17px ui-monospace,SFMono-Regular,Menlo,monospace;
  letter-spacing:.03em; padding:0 6px; border-radius:2px; border:1px solid currentColor;
  white-space:nowrap; }
.boots.lisovky { color:var(--home); }
.boots.no { color:var(--mark); }
.boots.turf { color:var(--away); }
.conf { font:600 10px/16px ui-monospace,SFMono-Regular,Menlo,monospace; letter-spacing:.06em;
  text-transform:uppercase; color:var(--faint); }
.conf.low { color:var(--away); }
.meta { margin:2px 0 0; display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
.kit { display:inline-flex; vertical-align:-2px; margin-left:6px; border-radius:2px;
  overflow:hidden; border:1px solid var(--rule); height:13px; }
.kit i { display:block; width:9px; height:100%; }
h2 .kit { height:15px; }
h2 .kit i { width:11px; }
.more { font:600 11px/17px ui-monospace,SFMono-Regular,Menlo,monospace; color:var(--muted);
  background:var(--sunk); border:1px solid var(--rule); border-radius:2px;
  padding:0 7px; cursor:pointer; }
.more:hover, .more.open { color:var(--ink); border-color:var(--muted); }
dialog#prog { border:0; padding:0; background:none; max-width:min(560px, 94vw); width:100%; }
dialog#prog::backdrop { background:rgba(0,0,0,.5); }
.progbox { background:var(--surface); color:var(--ink); border:1px solid var(--rule);
  border-radius:4px; box-shadow:var(--shadow); padding:18px 20px 20px; }
.progbox header { display:flex; justify-content:space-between; align-items:baseline;
  gap:12px; margin-bottom:14px; }
.progbox h3 { margin:0; font-size:15px; font-weight:640; }
.progbox .x { border:0; background:none; color:var(--faint); font:400 24px/1 system-ui,sans-serif;
  cursor:pointer; padding:0 2px; }
.progbox .x:hover { color:var(--ink); }
.programme { list-style:none; margin:0; padding:0; display:grid; gap:10px; }
.programme li { display:flex; flex-wrap:wrap; gap:4px 10px; align-items:baseline;
  font-size:14.5px; padding-bottom:9px; border-bottom:1px solid var(--rule); }
.programme li:last-child { border-bottom:0; padding-bottom:0; }
.programme li.self { color:var(--accent); font-weight:600; }
.programme .who { flex:1 1 220px; min-width:0; }
.programme .meta2 { display:flex; gap:8px; align-items:baseline; margin-left:auto; }
.programme b { font:600 13.5px/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  font-variant-numeric:tabular-nums; }
.programme i { font-style:normal; font-size:12px; color:var(--faint); white-space:nowrap; }
.h2h { font:600 11px/17px ui-monospace,SFMono-Regular,Menlo,monospace; color:var(--muted);
  background:var(--sunk); border:1px solid var(--rule); border-radius:2px;
  padding:0 7px; margin-left:8px; cursor:pointer; white-space:nowrap; }
.h2h:hover { color:var(--ink); border-color:var(--muted); }
.hsum { margin:-6px 0 14px; font-size:13px; color:var(--faint); }
.hist { list-style:none; margin:0; padding:0; display:grid; gap:14px;
  max-height:min(62vh, 640px); overflow-y:auto; }
.hist li { padding-bottom:12px; border-bottom:1px solid var(--rule); }
.hist li:last-child { border-bottom:0; padding-bottom:0; }
.hline { display:flex; flex-wrap:wrap; gap:4px 10px; align-items:baseline; font-size:14.5px; }
.hist .who { flex:1 1 140px; min-width:0; }
.hist .hf { font:400 12px/1 ui-monospace,SFMono-Regular,Menlo,monospace; color:var(--faint); }
.hist .meta2 { display:flex; gap:8px; align-items:baseline; margin-left:auto; }
.hist i { font-style:normal; font-size:12px; color:var(--faint); white-space:nowrap; }
.hist .rep { margin:6px 0 0; font-size:13.5px; line-height:1.5; color:var(--muted); }
.hist .ref { margin:3px 0 0; font-size:12px; color:var(--faint); }
.programme a.tlink { color:inherit; text-decoration:none; border-bottom:1px solid var(--rule); }
.programme a.tlink:hover { color:var(--accent); border-color:currentColor; }
td a.tlink { color:inherit; text-decoration:none; border-bottom:1px solid var(--rule); }
td a.tlink:hover { color:var(--accent); border-color:currentColor; }
/* The group table, behind the Tabulka tab. Zones are a stripe down the place
   column and a rule under the last place of each, so it reads as psmf.cz's
   does; Výhled says what each side is still playing for. */
.gt table { min-width:720px; } .gt td.out .rng{display:block;margin:5px 0 0}
.gt td, .gt th { padding:9px 10px; }
.gt td.pos { font:600 13px/1 ui-monospace,SFMono-Regular,Menlo,monospace; text-align:right;
  width:40px; border-left:3px solid transparent; color:var(--muted); }
.gt tr.z-up td.pos { border-left-color:var(--home); }
.gt tr.z-third td.pos { border-left-color:color-mix(in srgb, var(--home) 45%, transparent); }
.gt tr.z-down td.pos { border-left-color:var(--away); }
.gt tr.cut td { border-bottom:2px solid var(--muted); }
.gt tr.me td { background:color-mix(in srgb, var(--mark) 16%, transparent); }
.gt tr.me .tn { font-weight:650; }
.gt .tn { display:inline-flex; align-items:center; gap:7px; white-space:nowrap; }
.gt .tn .kit { margin:0; }
.gt td.b { font-weight:700; font-size:17px; color:var(--ink); }
/* Points decide the table, the score only breaks ties: smaller and quieter. */
.gt td.sk { font-size:12.5px; color:var(--muted); }
.gt td.b sup { color:var(--away); font-size:10.5px; margin-left:2px; }
.gt td.out { white-space:nowrap; }
.gt .mvs { font:600 10.5px/1 ui-monospace,SFMono-Regular,Menlo,monospace; letter-spacing:.06em; color:var(--faint); padding:4px 6px; }
.sezpick { margin:0 0 14px; }
.sezpick select { max-width:calc(100vw - 120px); }
.st { display:inline-block; font:600 10.5px/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  letter-spacing:.06em; text-transform:uppercase; padding:4px 6px; border-radius:2px;
  white-space:nowrap; color:var(--faint); }
.st.up, .st.upd { background:color-mix(in srgb, var(--home) 20%, transparent); color:var(--home); }
.st.upr, .st.t3 { box-shadow:inset 0 0 0 1px var(--home); color:var(--home); }
.st.dnr { box-shadow:inset 0 0 0 1px var(--away); color:var(--away); }
.st.dn { background:color-mix(in srgb, var(--away) 20%, transparent); color:var(--away); }
.gt .rng { font:600 12px/1 ui-monospace,SFMono-Regular,Menlo,monospace; color:var(--muted);
  margin-left:8px; }
.gt th.track { width:34%; min-width:220px; }
.rgbar { position:relative; height:20px; }
.rgbar i { position:absolute; top:0; bottom:0; }
.rgbar i.zu { background:color-mix(in srgb, var(--home) 14%, transparent); }
.rgbar i.zt { background:color-mix(in srgb, var(--home) 7%, transparent); }
.rgbar i.zd { background:color-mix(in srgb, var(--away) 14%, transparent); }
.rgbar .rspan { position:absolute; top:7px; height:6px; margin-left:-3px; padding-right:6px;
  box-sizing:content-box; border-radius:3px; background:var(--faint); opacity:.6; }
.rgbar .rspan.up { background:var(--home); opacity:.75; }
.rgbar .rspan.dn { background:var(--away); opacity:.75; }
.rgbar .rdot { position:absolute; top:4px; width:12px; height:12px; margin-left:-6px;
  border-radius:50%; background:var(--ink); border:2px solid var(--surface); box-sizing:border-box; }
.rgbar.me .rspan { background:var(--accent); opacity:.9; }
.rgax { position:relative; height:12px; margin-top:8px; font:600 10px/12px ui-monospace,SFMono-Regular,Menlo,monospace;
  letter-spacing:0; color:var(--faint); }
.rgax span { position:absolute; transform:translateX(-50%); }
.togo { display:flex; flex-direction:column; gap:3px; font-size:13.5px; white-space:nowrap; }
.gt .togo { flex-direction:row; align-items:center; gap:8px; }
.togo .nx { position:relative; font:600 11.5px/1 ui-monospace,SFMono-Regular,Menlo,monospace; color:var(--muted);
  padding:3px 5px; border:1px solid var(--rule); border-radius:2px; cursor:default; }
.togo .nx .pop { display:none; position:absolute; right:0; top:calc(100% + 6px); z-index:5; flex-direction:column; gap:5px;
  padding:10px 12px; background:var(--surface); border:1px solid var(--rule); box-shadow:0 4px 14px rgba(0,0,0,.12);
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; font-size:13.5px; font-weight:400; line-height:1.3; color:var(--ink); }
.togo .nx.up .pop { top:auto; bottom:calc(100% + 6px); }
.togo .nx:hover .pop, .togo .nx:focus .pop { display:flex; }
.togo .when { color:var(--faint); font:600 11.5px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace; margin-right:7px; }
.togo .op, .gt .op { color:var(--faint); font-size:12px; margin-left:4px; }
/* On a phone the record is psmf.cz's to show: its three columns go, so the
   outlook is on screen and only the remaining matches scroll. */
@media (max-width:640px) {
  .gt .hx, .gt .tn .kit { display:none; }
  .gt table { min-width:0; }
  .gt td, .gt th { padding:8px 6px; }
  .gt td.pos { width:30px; }
  .gt .tn { white-space:normal; }
  .gt td.out .rng { display:block; margin:5px 0 0; }
  .st { letter-spacing:.02em; padding:4px 5px; }
  .gt th.track { width:150px; min-width:150px; white-space:normal; line-height:1.3; }
  .rgax span.ev { display:none; }
}
/* Co když: the last rounds as a grid -- our next result down the side, the
   match that matters most to us across the top. */
.wi { background:var(--surface); border:1px solid var(--rule); border-radius:3px; padding:14px 16px; margin:0 0 16px; font-size:14px; }
.wih { margin:0 0 10px; font-weight:650; } .wih .op { font-weight:400; margin-left:6px; }
.wik { font:600 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace; letter-spacing:.08em; text-transform:uppercase; }
.wik.V { color:var(--home); } .wik.R { color:var(--muted); } .wik.P { color:var(--away); }
.wo { font-weight:650; } .wo.up { color:var(--home); } .wo.dn { color:var(--away); } .wo.mid { color:var(--ink); } .wo.goals, .wo.mix { color:var(--muted); }
.wig table { width:100%; min-width:0; border-collapse:collapse; }
.wig tbody tr:last-child td { border-bottom:1px solid var(--rule); }
.wig th, .wig td { white-space:normal; padding:8px 10px; text-align:center; border:1px solid var(--rule); font-size:13px; }
.wig thead th { font:600 11px/1.2 ui-monospace,SFMono-Regular,Menlo,monospace; letter-spacing:.06em; text-transform:uppercase; color:var(--muted); }
/* team names in the header are names, not labels: one sans face, as in the footnotes */
.wig thead .wm { font:400 13px/1.3 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; text-transform:none; letter-spacing:0; color:var(--ink); }
.wig thead .wm b { font-weight:600; } .wig thead .wm .op { color:var(--muted); }
.wig tbody th { text-align:left; width:22%; }
.wc b { display:block; } .wc span { font:600 11.5px/1 ui-monospace,SFMono-Regular,Menlo,monospace; color:var(--muted); }
.wc.up { background:color-mix(in srgb, var(--home) 16%, transparent); color:var(--home); }
.wc.t3 { background:color-mix(in srgb, var(--home) 7%, transparent); color:var(--home); }
.wo.t3 { color:var(--home); }
/* záchrana: safe but nothing won, so a lighter green than postup, in the Výhra label's colour */
.wc.sv { background:color-mix(in srgb, var(--home) 8%, transparent); color:var(--home); }
.wc.dn { background:color-mix(in srgb, var(--away) 16%, transparent); color:var(--away); }
.wc.mix, .wc.goals { color:var(--muted); background:repeating-linear-gradient(135deg, transparent 0 6px, color-mix(in srgb, var(--away) 10%, transparent) 6px 12px); }
.wifoot { list-style:none; margin:10px 0 0; padding:0; font-size:13px; color:var(--muted); } .wifoot li { margin:4px 0; }
.wifoot b { color:var(--ink); font-weight:600; }
.wt { list-style:none; margin:2px 0 0; padding:0; } .wifoot > li:has(> .wt) { display:flex; gap:4px; } .wifoot > li > .wt { margin:0; }
.wt .wt { margin:3px 0 3px 4px; padding-left:12px; border-left:2px solid var(--rule); } .wt li { margin:3px 0; }
.wmany { font-style:italic; }
@media (max-width:640px) { .wi { padding:12px; } .wig th, .wig td { padding:7px 4px; font-size:12.5px; } .wig .hx { display:none; } .wig tbody th { width:auto; } }
.gtleg { display:flex; gap:6px 18px; flex-wrap:wrap; margin:10px 0 4px; font-size:12.5px; color:var(--muted); }
.gtleg i { display:inline-block; width:11px; height:11px; border-radius:2px; margin-right:6px; vertical-align:-1px; }
.gtleg i.zu { background:var(--home); } .gtleg i.zd { background:var(--away); }
/* Rozpis | Tabulka. Labels on a rule, the open one
   underlined in the accent -- tabs rather than buttons, so they read as views
   of one team. The fixtures stay the default; the choice rides in the URL. */
.tabs { display:flex; gap:4px; margin:0 0 16px; border-bottom:1px solid var(--rule);
  overflow-x:auto; }
.tabs button { font:600 12px/1 ui-monospace,SFMono-Regular,Menlo,monospace; letter-spacing:.1em;
  text-transform:uppercase; padding:12px 14px 11px; margin-bottom:-1px; border:0;
  border-bottom:2px solid transparent; background:none; color:var(--faint); cursor:pointer;
  white-space:nowrap; }
.tabs button:hover { color:var(--ink); }
.tabs button[aria-selected="true"] { color:var(--ink); border-bottom-color:var(--accent); }
@media (max-width:640px) { .tabs button { padding:12px 10px 11px; letter-spacing:.06em; } }
.tabpane[hidden] { display:none; }
.res { font:600 12.5px/1 ui-monospace,SFMono-Regular,Menlo,monospace;
  font-variant-numeric:tabular-nums; padding:2px 6px; border-radius:2px;
  background:var(--sunk); color:var(--muted); white-space:nowrap; }
.res.win { color:var(--home); }
.res.loss { color:var(--away); }
.res.draw { color:var(--muted); }
.res.prov { opacity:.65; font-style:italic; }
.res.pend { color:var(--faint); background:transparent; border:1px dashed var(--rule); }
.role { font:600 10.5px/17px ui-monospace,SFMono-Regular,Menlo,monospace;
  letter-spacing:.03em; padding:0 6px; border-radius:2px; white-space:nowrap;
  color:var(--faint); border:1px solid var(--rule); }
.glove { color:var(--muted); flex:none; }
.capt { display:inline-flex; align-items:center; justify-content:center; flex:none;
  width:16px; height:16px; border-radius:50%; border:1px solid currentColor;
  color:var(--faint); font:700 10px/1 ui-monospace,SFMono-Regular,Menlo,monospace; }
.clash { font:600 10.5px/17px ui-monospace,SFMono-Regular,Menlo,monospace;
  letter-spacing:.03em; padding:0 6px; border-radius:2px; white-space:nowrap;
  color:var(--away); border:1px solid currentColor; margin-left:8px; }
tr.warn td { background:color-mix(in srgb, var(--away) 9%, transparent); }
.pin { display:inline-flex; vertical-align:-3px; margin-left:5px; color:var(--faint); }
/* leading the venue column, so the pins line up down the table */
.pin.lead { margin:0 7px 0 0; }
.pin:hover { color:var(--accent); }
.empty { color:var(--faint); font-size:14px; }
.loading { display:flex; align-items:center; gap:12px; color:var(--faint); font-size:15px;
  padding:28px 0; }
.loading[hidden] { display:none; }
.sp { width:18px; height:18px; flex:none; border-radius:50%;
  border:2px solid var(--rule); border-top-color:var(--accent);
  animation:spin .8s linear infinite; }
@keyframes spin { to { transform:rotate(360deg); } }
@media (prefers-reduced-motion:reduce) { .sp { animation-duration:2.4s; } }
footer { margin-top:46px; padding-top:20px; border-top:1px solid var(--rule);
  font-size:12.5px; color:var(--faint); }
a { color:var(--accent); }
a:focus-visible, tr:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
@media (prefers-reduced-motion:reduce) { * { animation:none!important; transition:none!important; } }
"""

# Shared by both pages: the venue records, the map link and the card. The
# bar under each card is scaled to the largest pitch in the directory on
# both, so a card reads the same wherever it is drawn.
VENUE_JS = r"""
const D = JSON.parse(document.getElementById('psmf-data').textContent);
D.teams = [];
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const mx = Math.max(...Object.values(D.venues).map(v => v.area));

function bootsTag(v) {
  return v.boots ? `<span class="boots ${v.bootsClass}">${esc(v.boots)}</span>` : '';
}

// Where a tap on the coordinates should land. Android and iOS hand them to
// whatever navigation app is installed; a desktop has no such handler, so it
// gets mapy.com, which is the one people here actually use.
const ua = navigator.userAgent || '';
const isAndroid = /Android/i.test(ua);
const isIOS = /iPad|iPhone|iPod/i.test(ua) ||
  (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
function mapHref(v) {
  const q = encodeURIComponent(v.venue + ' ' + v.code);
  if (isAndroid) return `geo:${v.lat},${v.lon}?q=${v.lat},${v.lon}(${q})`;
  if (isIOS) return `https://maps.apple.com/?ll=${v.lat},${v.lon}&q=${q}`;
  return `https://mapy.com/zakladni?source=coor&id=${v.lon},${v.lat}` +
         `&x=${v.lon}&y=${v.lat}&z=18`;
}
const PIN = '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">' +
  '<path fill="currentColor" d="M12 2a7 7 0 0 0-7 7c0 5.2 7 13 7 13s7-7.8 7-13a7 7 0 0 0-7-7z' +
  'm0 9.6A2.6 2.6 0 1 1 12 6.4a2.6 2.6 0 0 1 0 5.2z"/></svg>';

function mapLink(v, cls) {
  const t = `Otevřít ${esc(v.venue)} v mapě`;
  return `<a class="pin${cls ? ' ' + cls : ''}" href="${mapHref(v)}" target="_blank"
    rel="noopener noreferrer" title="${t}" aria-label="${t}">${PIN}</a>`;
}

function card(v, sub) {
  const kind = v.kind.indexOf('section') === 0
    ? `hřiště ${v.kind.split('_')[1]} ze ${v.kind.split('_')[3]}` : 'celé hřiště';
  return `<article class="card">
    <figure><img src="${v.img}" alt="Ortofoto hřiště ${esc(v.venue)} se zakresleným obdélníkem"
      loading="lazy"${v.fp ? ` style="object-position:${v.fp[0]}% ${v.fp[1]}%"` : ' class="whole"'}></figure>
    <div class="body">
      <header class="ch">
        <h3>${esc(v.venue)} <code>${esc(v.code)}</code>${mapLink(v)}</h3>
        <p class="d">${v.l} &times; ${v.w} m</p>
      </header>
      <div class="bar"><i style="width:${(100 * v.area / mx).toFixed(1)}%"></i><span>${v.area} m&sup2;</span></div>
      ${sub || ''}
      ${v.boots ? `<p class="meta">${bootsTag(v)}</p>` : ''}
      <p class="nt">${kind} &middot; ${esc(v.exact)} m${v.bootsText ? ' &middot; ' + esc(v.bootsText) : ''}</p>
    </div></article>`;
}

"""

THEME_JS = r"""
// ---- theme: system by default, with an explicit choice remembered.
const THEMES = [
  ['auto',  'motiv: systém'],
  ['light', 'motiv: světlý'],
  ['dark',  'motiv: tmavý'],
];
const themeBtn = document.getElementById('theme');
let themeIdx = 0;
try {
  const stored = localStorage.getItem('psmf-theme');
  const n = THEMES.findIndex(t => t[0] === stored);
  if (n > 0) themeIdx = n;
} catch (e) { }

function applyTheme() {
  const [name, text] = THEMES[themeIdx];
  const root = document.documentElement;
  if (name === 'auto') root.removeAttribute('data-theme');
  else root.setAttribute('data-theme', name);
  themeBtn.textContent = text;
  try {
    if (name === 'auto') localStorage.removeItem('psmf-theme');
    else localStorage.setItem('psmf-theme', name);
  } catch (e) { /* private window, blocked storage: the toggle still works */ }
}
themeBtn.addEventListener('click', () => {
  themeIdx = (themeIdx + 1) % THEMES.length;
  applyTheme();
});
applyTheme();

"""

RENDER_ALL = r"""
function renderAll() {
  document.getElementById('all').innerHTML = Object.values(D.venues)
    .sort((a, b) => b.area - a.area).map(v => card(v, '')).join('');
}

"""

JS = VENUE_JS + THEME_JS + r"""
// PSMF writes the score home:away, and the row already says which we were, so
// it is shown as written; the colour carries the outcome.
function outcome(f) {
  if (!f.s) return null;
  const p = f.s.split(':').map(Number);
  if (p.length !== 2 || p.some(isNaN)) return null;
  const [us, them] = f.h ? [p[0], p[1]] : [p[1], p[0]];
  return us > them ? 'win' : us < them ? 'loss' : 'draw';
}
function resultTag(f) {
  const o = outcome(f);
  // An empty slot rather than an empty cell: the column is there all season and
  // a dash says the score is coming, where nothing at all reads as a mistake.
  if (!o) return '<span class="res pend" title="Zatím se nehrálo">&ndash;</span>';
  // Turned round to this team's goals first. psmf.cz writes every score
  // home:away, so an away win came out as "1:7" coloured as a win, which reads
  // as a thrashing until you work out which end of it is yours.
  const sc = f.h ? f.s : ourWay(f.s);
  // A provisional score is the one a player phoned in; the referee's may differ.
  return f.of
    ? `<span class="res ${o}">${esc(sc)}</span>`
    : `<span class="res ${o} prov" title="Předběžný výsledek, ještě není oficiální">${esc(sc)}*</span>`;
}

function kit(sw, kitText) {
  if (!sw || !sw.length) return '';
  return `<span class="kit" title="${esc(kitText)}">` +
    sw.map(c => `<i style="background:${c}"></i>`).join('') + '</span>';
}

// Two sides clash when a glance does not separate the shirts. Shorts are left
// out of it -- they are the part after the comma, and nobody is told apart by
// their shorts.
//
// Distance in plain RGB, under 120 of a possible 441: crude, but it makes the
// calls people make on the pitch, navy against black and red against maroon.
// A two-tone shirt gets a second look: white-red against white-blue-yellow
// share their base, but the second colour separates them at any distance, so
// that is not a clash. A plain shirt has no second colour to save it, so white
// against white-blue still is.
function rgb(h) {
  return [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
}
function apart(p, q) {
  const [x, y] = [rgb(p), rgb(q)];
  return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]) >= 120;
}
function clashes(a, b) {
  if (!a || !b || !a.length || !b.length) return false;
  if (apart(a[0], b[0])) return false;
  if (a.length > 1 && b.length > 1 && apart(a[1], b[1])) return false;
  return true;
}
// Opponents are named, not linked, so match them by name; a name shared across
// divisions is ambiguous, and an ambiguous kit is worse than none.
const kitByName = new Map();

// ---- what else is on at the same ground ------------------------------------
// Built here rather than shipped: every match is already in the blob twice,
// once from each side, so the index costs a pass over the fixtures instead of
// another 400 kB of JSON. Grouping is by venue name, which puts Pražačka 1-3
// and Mikulova 1-4 together and keeps Běchovice 2 apart from SC Běchovice --
// same name, one ground; different name, different areál.
const nameToIdx = new Map();
const minutes = t => {
  const m = /(\d{1,2}):(\d{2})/.exec(t || '');
  return m ? +m[1] * 60 + +m[2] : 0;
};
const ground = c => (D.venues[c] ? D.venues[c].venue : c);

const programme = new Map();          // "ground|date" -> [match]

// Everything derived from the team list, built once it has arrived. The page
// renders its pitches before this runs.
function indexTeams() {
  keys = D.teams.map(t => fold(label(t)));
  D.teams.forEach((t, i) => {
    const lower = t.name.toLowerCase();
    nameToIdx.set(lower, nameToIdx.has(lower) ? null : i);
    kitByName.set(lower, kitByName.has(lower) ? null : t);
  });
  const seen = new Set();
  D.teams.forEach(t => t.fx.forEach(f => {
    const home = f.h ? t.name : f.o, away = f.h ? f.o : t.name;
    const id = `${f.d}|${f.t}|${f.c}|${home}|${away}`;
    if (seen.has(id)) return;
    seen.add(id);
    const k = `${ground(f.c)}|${f.d}`;
    if (!programme.has(k)) programme.set(k, []);
    programme.get(k).push({ tm: f.t, c: f.c, home, away, div: t.div, id, s: f.s, of: f.of });
  }));
  // Kickoff first, then pitch: at Pražačka three matches start at 19:30 and
  // without the second key they land in whatever order the team walk produced,
  // so P3 could sit above P1. Numeric collation keeps MIKU10 after MIKU4.
  programme.forEach(list => list.sort((a, b) =>
    minutes(a.tm) - minutes(b.tm) || a.c.localeCompare(b.c, 'cs', { numeric: true })));
}

function teamLink(name) {
  const i = nameToIdx.get((name || '').toLowerCase());
  return (i === undefined || i === null)
    ? esc(name) : `<a href="#" class="tlink" data-i="${i}">${esc(name)}</a>`;
}

// A dialog rather than a row inside the table: the table carries a 720px
// minimum and scrolls sideways on a phone, and a nested row inherits that, so
// the programme ended up needing a horizontal scroll of its own. The dialog is
// free of the table and can wrap.
function programmeChip(f, t) {
  const list = programme.get(`${ground(f.c)}|${f.d}`) || [];
  if (list.length < 2) return '';
  const mine = `${f.d}|${f.t}|${f.c}|${f.h ? t.name : f.o}|${f.h ? f.o : t.name}`;
  return `<button type="button" class="more" data-date="${esc(f.d)}" data-code="${esc(f.c)}"
    data-mine="${esc(mine)}" title="Co se ještě hraje na tomto hřišti">+${list.length - 1}</button>`;
}

function openProgramme(date, code, mine) {
  const list = programme.get(`${ground(code)}|${date}`) || [];
  const items = list.map(mm => {
    const self = mm.id === mine;
    return `<li${self ? ' class="self"' : ''}>
      <b>${esc(mm.tm)}</b>
      <span class="who">${self ? esc(mm.home) + ' – ' + esc(mm.away)
                               : teamLink(mm.home) + ' – ' + teamLink(mm.away)}</span>
      <span class="meta2">${mm.s ? `<span class="res${mm.of ? '' : ' prov'}"${mm.of ? ''
        : ' title="Předběžný výsledek"'}>${esc(mm.s)}${mm.of ? '' : '*'}</span>` : ''}
        <i>${esc(mm.div)}</i><code>${esc(mm.c)}</code></span></li>`;
  }).join('');
  const dlg = document.getElementById('prog');
  dlg.setAttribute('aria-label', 'Program na hřišti');
  dlg.innerHTML = `<div class="progbox">
      <header><h3>${esc(ground(code))} &middot; ${esc(date)}</h3>
        <button type="button" class="x" value="cancel" aria-label="Zavřít">&times;</button></header>
      <ul class="programme">${items}</ul>
    </div>`;
  if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
}

// ---- what happened last time -----------------------------------------------
// The balance itself rides in the fixture, so the chips are drawn with the
// table. The matches behind them are a file per team, fetched the first time
// one is opened: the league's write-ups run to 30 MB and nobody reads more
// than the team they picked.
const histCache = new Map();          // team slug -> promise of its meetings

function histFor(t) {
  if (!histCache.has(t.sl)) {
    histCache.set(t.sl, fetch(`${HIST_DIR}/${t.sl}.json`)
      .then(r => { if (!r.ok) throw new Error(r.status); return r.json(); }));
  }
  return histCache.get(t.sl);
}

// The score as psmf.cz writes it is home:away. In a history read from one
// team's side that flips meaning every other line, so it is turned round to
// ours:theirs and the row says which side we were.
const ourWay = s => s.split(':').reverse().join(':');

function tally(list) {
  const t = { w: 0, d: 0, l: 0, gf: 0, ga: 0 };
  list.forEach(m => {
    const p = (m.h ? m.s : ourWay(m.s)).split(':').map(Number);
    t.gf += p[0]; t.ga += p[1];
    if (m.r === 'W') t.w++; else if (m.r === 'L') t.l++; else t.d++;
  });
  return t;
}

// "2026-06-16" -> "16. 6. 2026"
const dmy = d => {
  const p = /(\d{4})-(\d{2})-(\d{2})/.exec(d || '');
  return p ? `${+p[3]}. ${+p[2]}. ${p[1]}` : (d || '');
};

// ---- the only biography the league keeps ------------------------------------
// psmf.cz has no description of a team: no founding date, no history, nothing
// on its page but the season you are looking at. What the league does record is
// which division everyone was in, every season back to 2007, and that is enough
// to say how long a team has been here and how far it has travelled.
const SEASON = { p: 'podzim', j: 'jaro' };
const seasonName = c => `${SEASON[c[0]]} ${c.slice(1)}`;
const seasonFrom = c => `${c[0] === 'p' ? 'podzimu' : 'jara'} ${c.slice(1)}`;
// 1 ligu, 2-4 ligy, 5+ lig -- and "o ligu" rather than "o 1 ligu".
const leagues = n => n === 1 ? 'o ligu' : `o ${n} ${n < 5 ? 'ligy' : 'lig'}`;

// The group table, above the fixtures: psmf.cz's own table (`D.groups`, the
// výsledná one, which carries deductions and orders ties by the rules), with
// what each team still has to play and every place it can still finish.
function groupRace(rows, left) {
  // Every way the remaining matches can end -- win, draw or loss, no scores --
  // and the best and worst place each team reaches in any of them. Teams level
  // on points are split by the mini-table of their meetings where its points
  // decide; where only goals could, either order counts as possible.
  const names = rows.map(r => r[0]);
  const idx = new Map(names.map((n, i) => [n, i]));
  const N = names.length;
  const best = Array(N).fill(N + 1), worst = Array(N).fill(0);
  const base = rows.map(r => r[7]);
  const L = left.map(m => [idx.get(m.home), idx.get(m.away)]).filter(m => m[0] != null && m[1] != null);
  // head-to-head points and goals already banked, pairwise
  const T = tieBase(rows, left.played, L), h2h = T.h2h;
  const settle = (pts, os) => {
    for (let x = 0; x < N; x++) {
      const tied = [];
      let above = 0;
      for (let y = 0; y < N; y++) {
        if (pts[y] > pts[x]) above++;
        else if (pts[y] === pts[x]) tied.push(y);
      }
      let lo = above, hi = above;
      if (tied.length > 1) for (const y of tied) if (y !== x) {
        const v = tieCmp(T, tied, x, y, os);
        if (v === 1) { lo++; hi++; } else if (v === 0.5) hi++;
      }
      if (lo + 1 < best[x]) best[x] = lo + 1;
      if (hi + 1 > worst[x]) worst[x] = hi + 1;
    }
  };
  if (L.length <= 11) {
    const total = 3 ** L.length, pts = base.slice(), os = Array(L.length).fill(0);
    for (let k = 0; k < total; k++) {
      let c = k;
      const undo = [];
      for (let j = 0; j < L.length; j++) {
        const [a, b] = L[j], o = c % 3; c = (c - o) / 3; os[j] = o;
        if (o === 0) { pts[a] += 2; h2h[a][b] += 2; undo.push([a, b, 2, 0]); }
        else if (o === 1) { pts[a]++; pts[b]++; h2h[a][b]++; h2h[b][a]++; undo.push([a, b, 1, 1]); }
        else { pts[b] += 2; h2h[b][a] += 2; undo.push([a, b, 0, 2]); }
      }
      settle(pts, os);
      for (const [a, b, pa, pb] of undo) { pts[a] -= pa; pts[b] -= pb; h2h[a][b] -= pa; h2h[b][a] -= pb; }
    }
  } else {
    // Too many to walk: the plain bounds, counting every tie against us.
    const max = names.map((n, i) => base[i] + 2 * L.filter(m => m[0] === i || m[1] === i).length);
    for (let x = 0; x < N; x++) {
      best[x] = 1 + base.filter((p, y) => y !== x && p > max[x]).length;
      worst[x] = 1 + max.filter((p, y) => y !== x && p >= base[x]).length;
    }
  }
  return {best, worst};
}

// The order of teams level on points, by SŘ čl. 10: the mini-table's points,
// its goal difference and goals, then the overall goal difference. A match
// still to play has no goals yet, so a win is +1 or better, a draw nothing, a
// loss -1 or worse; and where two of the level sides still meet each other the
// mini-table cannot be read past its points. Returns 1 when y finishes above
// x, 0 when below, 0.5 when only goals not yet scored can say.
function tieCmp(T, tied, x, y, os) {
  const {h2h, gl, gd, gf, L} = T;
  const sum = (i, f) => tied.reduce((s, j) => s + (j === i ? 0 : f(i, j)), 0);
  // 1. mini-table points (with two level, that is just their meetings)
  const a = sum(y, (i, j) => h2h[i][j]), b = sum(x, (i, j) => h2h[i][j]);
  if (a !== b) return a > b ? 1 : 0;
  // 2. four or more level: the meeting of the two still level decides next
  if (tied.length >= 4 && h2h[y][x] !== h2h[x][y]) return h2h[y][x] > h2h[x][y] ? 1 : 0;
  // 3.-4. the mini-table's goal difference, then its goals; 5.-6. the same
  // over the whole season. Goals still to come are known only by their sign,
  // so each is the range of (y's figure - x's), with a meeting of x and y
  // counted once for both of them: a 1:0 there is +1 to one and -1 to the
  // other, and a draw adds the same goals to each.
  const diff = mini => { let gl0 = 0, gh = 0, fl = 0, fh = 0;
    const add = (a, b, c, d) => { gl0 += a; gh += b; fl += c; fh += d; };
    L.forEach(([p, q], j) => {
      const o = os[j], hasX = p === x || q === x, hasY = p === y || q === y;
      if (!hasX && !hasY) return;
      const other = hasX && hasY ? null : (p === x || p === y) ? q : p;
      if (mini && other !== null && !tied.includes(other)) return;
      const yWins = hasY && ((p === y) === (o === 0)) && o !== 1;
      const xWins = hasX && ((p === x) === (o === 0)) && o !== 1;
      if (hasX && hasY) {  // they meet
        if (o === 1) return;
        if (yWins) add(2, Infinity, 1, Infinity); else add(-Infinity, -2, -Infinity, -1);
      } else if (hasY) {
        if (o === 1) add(0, 0, 0, Infinity); else if (yWins) add(1, Infinity, 1, Infinity); else add(-Infinity, -1, 0, Infinity);
      } else {
        if (o === 1) add(0, 0, -Infinity, 0); else if (xWins) add(-Infinity, -1, -Infinity, -1); else add(1, Infinity, -Infinity, 0);
      }
    });
    return [gl0, gh, fl, fh];
  };
  // 1 y above, 0 x above, null level, '1=' y above or level, '0=' x above or
  // level, 0.5 either way
  const decide = ([a, b, c, d]) => (a > 0 || (a >= 0 && c > 0)) ? 1 : (b < 0 || (b <= 0 && d < 0)) ? 0
    : (a === 0 && b === 0 && c === 0 && d === 0) ? null
    : (a >= 0 && c >= 0) ? '1=' : (b <= 0 && d <= 0) ? '0=' : 0.5;
  const md = i => sum(i, (p, q) => gl[p][q] - gl[q][p]), mf = i => sum(i, (p, q) => gl[p][q]);
  const [ma, mb, mc, mdd] = diff(true), dm = md(y) - md(x), fm = mf(y) - mf(x);
  const m = decide([ma + dm, mb + dm, mc + fm, mdd + fm]);
  if (m === 1 || m === 0 || m === 0.5) return m;
  const [oa, ob, oc, od] = diff(false), dg = gd[y] - gd[x], fg = gf[y] - gf[x];
  const v = decide([oa + dg, ob + dg, oc + fg, od + fg]);
  // level in the mini-table, or possibly: the season's goals settle it only
  // if they point the same way; past them the rules go to a play-off or the lot
  if (m === null) return v === 1 || v === 0 ? v : 0.5;
  if (m === '1=') return v === 1 ? 1 : 0.5;
  return v === 0 ? 0 : 0.5;
}

function tieBase(rows, played, L) {
  const N = rows.length, idx = new Map(rows.map((r, i) => [r[0], i]));
  const h2h = Array.from({length: N}, () => Array(N).fill(0));
  const gl = Array.from({length: N}, () => Array(N).fill(0));
  for (const m of played) {
    const a = idx.get(m.home), b = idx.get(m.away);
    if (a == null || b == null) continue;
    h2h[a][b] += m.hg > m.ag ? 2 : m.hg === m.ag ? 1 : 0;
    h2h[b][a] += m.ag > m.hg ? 2 : m.hg === m.ag ? 1 : 0;
    gl[a][b] += m.hg; gl[b][a] += m.ag;
  }
  const pairLeft = new Set(L.flatMap(([a, b]) => [a * 64 + b, b * 64 + a]));
  return {idx, h2h, gl, gd: rows.map(r => r[5] - r[6]), gf: rows.map(r => r[5]), L, pairLeft};
}

// Co když: the last rounds, from the picked team's side. Every way the matches
// left can end, where the team finishes in each, laid out as a grid -- its own
// next result down the side, the one other match that matters most across the
// top -- with a footnote wherever a third match still decides.
function whatIfScen(rows, left, me) {
  const N = rows.length;
  const pre = tieBase(rows, left.played, []);
  const L = left.map(m => [pre.idx.get(m.home), pre.idx.get(m.away)]);
  const T = tieBase(rows, left.played, L);
  const x = T.idx.get(me), pts = rows.map(r => r[7]);
  const total = 3 ** L.length, os = Array(L.length).fill(0);
  const lo = new Uint8Array(total), hi = new Uint8Array(total);
  for (let k = 0; k < total; k++) {
    let c = k;
    for (let j = 0; j < L.length; j++) {
      const [a, b] = L[j], o = c % 3; c = (c - o) / 3; os[j] = o;
      const pa = o === 0 ? 2 : o === 1 ? 1 : 0;
      pts[a] += pa; pts[b] += 2 - pa; T.h2h[a][b] += pa; T.h2h[b][a] += 2 - pa;
    }
    let above = 0; const tied = [];
    for (let y = 0; y < N; y++) { if (pts[y] > pts[x]) above++; else if (pts[y] === pts[x]) tied.push(y); }
    let l = above, h = above;
    if (tied.length > 1) for (const y of tied) if (y !== x) {
      const v = tieCmp(T, tied, x, y, os); if (v === 1) { l++; h++; } else if (v === 0.5) h++;
    }
    lo[k] = l + 1; hi[k] = h + 1;
    for (let j = 0; j < L.length; j++) {
      const [a, b] = L[j], pa = os[j] === 0 ? 2 : os[j] === 1 ? 1 : 0;
      pts[a] -= pa; pts[b] -= 2 - pa; T.h2h[a][b] -= pa; T.h2h[b][a] -= 2 - pa;
    }
  }
  const res = (k, j) => Math.floor(k / 3 ** j) % 3;  // 0 home win, 1 draw, 2 away win
  return {lo, hi, total, res};
}

function whatIf(t, g, left, pos) {
  const N = g.r.length, me = t.name;
  const lastUp = g.up.length ? Math.max(...g.up) : 0;
  const firstDn = g.dn.length ? Math.min(...g.dn) : N + 1;
  // Only near the end: two rounds or fewer, and 3^12 at most to walk.
  const per = new Map();
  for (const m of left) for (const n of [m.home, m.away]) per.set(n, (per.get(n) || 0) + 1);
  if (!left.length || left.length > 12 || Math.max(...per.values()) > 2 || !per.has(me)) return '';
  const S = whatIfScen(g.r, left, me);
  const all = Array.from({length: S.total}, (_, k) => k);
  let b0 = N, w0 = 1;
  for (const k of all) { b0 = Math.min(b0, S.lo[k]); w0 = Math.max(w0, S.hi[k]); }
  const race = b0 <= lastUp || (g.t3 && b0 <= 3) ? 'up' : w0 >= firstDn ? 'dn' : '';
  if (!race || b0 === w0) return '';  // nothing at stake, or nothing left to decide
  // A third may still go up across groups, so it is a zone of its own.
  const third = g.t3 && N >= 3;
  const zone = p => p <= lastUp ? 'up' : third && p === 3 ? 't3' : p >= firstDn ? 'dn' : 'mid';
  const fate = k => { const z = zone(S.lo[k]);
    for (let p = S.lo[k] + 1; p <= S.hi[k]; p++) if (zone(p) !== z) return 'goals';
    return z; };
  const NAME = {up: 'postup', t3: 'možná postup', dn: 'sestup', mid: race === 'up' ? 'bez postupu' : 'záchrana', goals: 'rozhodne skóre'};
  const summ = ks => {
    let a = N, b = 1; const f = new Set();
    for (const k of ks) { a = Math.min(a, S.lo[k]); b = Math.max(b, S.hi[k]); f.add(fate(k)); }
    const lk = f.size === 1 ? [...f][0] : 'mix';  // every undecided cell says the same word
    return {a, b, f, lk, key: lk + a + '-' + b, ks};
  };
  const rng = s => s.a === s.b ? `${s.a}.` : `${s.a}.–${s.b}.`;
  const cls = s => s.f.size === 1 ? [...s.f][0] : 'mix';
  const label = s => s.f.size === 1 ? NAME[[...s.f][0]] : 'záleží';
  const sv = s => race !== 'up' && cls(s) === 'mid' ? ' sv' : '';
  const out = s => `<span class="wo ${cls(s)}">${label(s)}</span> ${rng(s)}`;
  // A match is said from the side of whichever team stands nearer us.
  const subj = j => { const m = left[j], p = pos.get(me);
    return Math.abs(pos.get(m.home) - p) <= Math.abs(pos.get(m.away) - p) ? 'h' : 'a'; };
  const phrase = (j, os) => {
    const m = left[j], s = subj(j), who = s === 'h' ? m.home : m.away, opp = s === 'h' ? m.away : m.home;
    const v = {'0': 'vyhraje', '1': 'remizuje', '2': 'prohraje', '01': 'vyhraje nebo remizuje', '12': 'prohraje nebo remizuje',
      '02': 'nehraje nerozhodně'}[os.map(o => s === 'h' ? o : 2 - o).sort().join('')];
    return `<b>${esc(who)}</b> ${v} <span class="op">s ${esc(opp)}</span>`;
  };
  // The match whose result settles the most of what is still open. A match
  // that changes the verdict (postup / bez postupu / ...) beats one that only
  // moves the range of places.
  const split = (ks, used) => {
    let best = null, bs = -1;
    for (let j = 0; j < left.length; j++) {
      if (used.includes(j)) continue;
      const parts = [0, 1, 2].map(o => summ(ks.filter(k => S.res(k, j) === o)));
      const dl = new Set(parts.map(p => p.lk)).size, dr = new Set(parts.map(p => p.key)).size;
      const done = parts.filter(p => p.f.size === 1).length;
      const score = dl > 1 ? 1000 + done * 10 + dl : dr > 1 ? done * 10 + dr : -1;
      if (score > bs) { bs = score; best = {j, byLabel: dl > 1}; }
    }
    return best;
  };
  // Results of that match that lead to the same verdict are one line, their
  // places joined: "vyhraje → bez postupu 3.–5.; remizuje → bez postupu 3.–6."
  // reads "vyhraje nebo remizuje → bez postupu 3.–6.".
  const branches = (ks, sp) => {
    const br = new Map();
    for (const o of [0, 1, 2]) {
      const sub = ks.filter(k => S.res(k, sp.j) === o), s0 = summ(sub), key = sp.byLabel ? s0.lk : s0.key;
      if (!br.has(key)) br.set(key, {os: [], ks: []});
      const e = br.get(key); e.os.push(o); e.ks.push(...sub);
    }
    // What we need first: the better outcome leads, so a footnote reads as
    // "we need X to happen", whichever way round the match is written.
    const rank = b => b.s.a * 2 + (b.s.f.has('dn') ? 100 : 0);
    return [...br.values()].map(e => ({os: e.os, s: summ(e.ks)})).sort((x, y) => rank(x) - rank(y));
  };
  const myJ = left.map((m, j) => j).filter(j => left[j].home === me || left[j].away === me);
  const mj = myJ[0], mm = left[mj], opp = mm.home === me ? mm.away : mm.home;
  const mine = o => all.filter(k => S.res(k, mj) === (mm.home === me ? o : 2 - o));
  const R = [['V', 'Výhra', 0], ['R', 'Remíza', 1], ['P', 'Prohra', 2]];
  const head = `<p class="wih">Co když… <span class="op">${esc(me)} – ${esc(opp)} (${pos.get(opp)}.)${
    myJ.length > 1 ? ', pak ještě jeden zápas' : ''}</span></p>`;

  // Across the top: the match that leaves the fewest cells undecided. With a
  // second match of our own still to play, that one -- it is ours to win.
  let j = null;
  if (myJ.length > 1) j = {j: myJ[1]};
  else {
    let bs = -1;
    for (let jj = 0; jj < left.length; jj++) {
      if (jj === mj) continue;
      let done = 0; const ks9 = new Set();
      for (const [, , o] of R) for (const c of [0, 1, 2]) {
        const sm = summ(mine(o).filter(k => S.res(k, jj) === c));
        if (sm.f.size === 1) done++; ks9.add(o + sm.key);
      }
      const score = done * 100 + ks9.size;
      if (ks9.size > 3 && score > bs) { bs = score; j = {j: jj}; }
    }
  }
  const used = j ? [mj, j.j] : [mj];
  // A footnote is a tree: a záleží outcome in it splits again on the next
  // match that decides, until every line is settled or no single match can
  // settle it ("rozhodne víc zápasů najednou").
  const expand = (ks, usedNow, depth) => {
    const sp = split(ks, usedNow);
    if (!sp) return null;
    if (!sp.byLabel) return {many: true};
    const u = usedNow.concat(sp.j);
    return {j: sp.j, br: branches(ks, sp).map(b => ({os: b.os, s: b.s,
      kids: b.s.f.size > 1 && depth < 3 ? expand(b.s.ks, u, depth + 1) : null}))};
  };
  const keyOf = n => n.many ? '*' : n.j + ':' + n.br.map(b => b.os.join('') + b.s.key + (b.kids ? '[' + keyOf(b.kids) + ']' : '')).join(';');
  const notes = [], noteIdx = new Map(); let many = false;
  const reg = n => { const k = keyOf(n); let i = noteIdx.get(k);
    if (!i) { notes.push(n); i = notes.length; noteIdx.set(k, i); } return i; };
  const MANY = '<span class="wmany">rozhodne víc zápasů najednou</span>';
  // Always open: one result a line, the match that decides a záleží indented
  // under it, so the whole way to a settled place reads top to bottom.
  const render = n => n.many ? `<ul class="wt"><li>${MANY}</li></ul>` : `<ul class="wt">${n.br.map(b =>
    `<li>${phrase(n.j, b.os)} → ${out(b.s)}${b.kids ? render(b.kids) : ''}</li>`).join('')}</ul>`;
  const cell = (ks, span) => {
    const s = summ(ks);
    let note = '';
    if (s.f.size > 1) {
      const n = expand(ks, used, 0);
      if (n && n.many) { note = '<sup>*</sup>'; many = true; }
      else if (n) note = `<sup>${reg(n)}</sup>`;
    }
    return `<td${span > 1 ? ` colspan="${span}"` : ''} class="wc ${cls(s)}${sv(s)}"><b>${label(s)}${note}</b><span>${rng(s)}</span></td>`;
  };
  // Neighbouring cells with the same settled verdict are one cell: a row that
  // reads "sestup" three times says it once, across.
  const row = sets => {
    const runs = [];
    for (const ks of sets) {
      const s = summ(ks), r = runs[runs.length - 1];
      if (r && s.f.size === 1 && r.s.f.size === 1 && r.s.lk === s.lk) { r.ks = r.ks.concat(ks); r.n++; r.s = summ(r.ks); }
      else runs.push({ks, n: 1, s});
    }
    return runs.map(r => cell(r.ks, r.n)).join('');
  };
  let grid;
  if (!j) {  // no other match moves us: one row, our result alone
    grid = `<table><thead><tr>${R.map(([c, w]) => `<th><span class="wik ${c}">${w}</span></th>`).join('')}</tr></thead>
      <tbody><tr>${R.map(([, , o]) => cell(mine(o), 1)).join('')}</tr></tbody></table>`;
  } else {
    const s = subj(j.j), m = left[j.j], who = s === 'h' ? m.home : m.away;
    const toO = c => s === 'h' ? c : 2 - c;
    const body = R.map(([c, w, o]) => `<tr><th><span class="wik ${c}">${w}</span></th>${
      row([0, 1, 2].map(cc => mine(o).filter(k => S.res(k, j.j) === toO(cc))))}</tr>`).join('');
    grid = `<table><thead><tr><th></th><th colspan="3" class="wm"><b>${esc(who)}</b> <span class="op">s ${esc(s === 'h' ? m.away : m.home)}</span></th></tr>
      <tr><th class="wm"><span class="hx">${esc(me)}</span></th><th>vyhraje</th><th>remizuje</th><th>prohraje</th></tr></thead>
      <tbody>${body}</tbody></table>`;
  }
  return `<div class="wi">${head}<div class="wig">${grid}</div>${notes.length || many
    ? `<ol class="wifoot">${notes.map(render).map((n, i) => `<li><sup>${i + 1}</sup> ${n}</li>`).join('')}${
      many ? '<li><sup>*</sup> rozhodne víc zápasů najednou</li>' : ''}</ol>` : ''}</div>`;
}

function groupBlock(t) {
  let g = D.groups && D.groups[t.div];
  if (!g) return null;
  const N = g.r.length;
  const members = new Set(g.r.map(r => r[0]));
  // The matches still to play, and the ones played, once each: every match is
  // in the blob twice, once from each side.
  const seen = new Set(), left = [], played = [];
  for (const x of D.teams) {
    if (x.div !== t.div || !members.has(x.name)) continue;
    for (const f of x.fx) {
      if (!members.has(f.o)) continue;
      const home = f.h ? x.name : f.o, away = f.h ? f.o : x.name;
      const key = home + '|' + away + '|' + f.d;
      if (seen.has(key)) continue;
      seen.add(key);
      const p = (f.s || '').split(':').map(Number);
      if (p.length === 2 && !p.some(isNaN)) played.push({home, away, hg: p[0], ag: p[1], d: f.d, of: f.of});
      else left.push({home, away, d: f.d, t: f.t, c: f.c});
    }
  }
  // A match with no score whose date has gone is usually one psmf.cz has
  // already counted -- a forfeit our copy has not caught up with. The table
  // says how many each side has still to play; a past match stays on the list
  // only while both sides are short of that.
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const when = m => { const p = (m.d.match(/\d+/g) || []).map(Number);
    return p.length >= 3 ? new Date(2000 + p[2] % 100, p[1] - 1, p[0]) : today; };
  const total = new Map(), owed = new Map();
  for (const x of D.teams) if (x.div === t.div && members.has(x.name))
    total.set(x.name, x.fx.filter(f => members.has(f.o)).length);
  g.r.forEach(r => owed.set(r[0], (total.get(r[0]) || 0) - r[1]));
  const future = left.filter(m => when(m) >= today), past = left.filter(m => when(m) < today);
  for (const m of future) for (const n of [m.home, m.away]) owed.set(n, owed.get(n) - 1);
  left.length = 0;
  left.push(...future);
  for (const m of past) if (owed.get(m.home) > 0 && owed.get(m.away) > 0) {
    left.push(m); owed.set(m.home, owed.get(m.home) - 1); owed.set(m.away, owed.get(m.away) - 1);
  }
  left.played = played;
  // psmf.cz's výsledná table lags the scores: the morning after a round it had
  // none of the scores phoned in the night before (průběžná had some). Those
  // matches had nowhere to go: scored, so not left to play, and not in the
  // table either -- the last round simply vanished, and in December 7-G read
  // "Zavináč sestupuje" when Zavináč had just won and we had lost. Fold every
  // score the table has not yet counted into it, latest first, while both sides
  // are short of their scored matches, and say so under the table.
  const scored = new Map();
  for (const m of played) for (const n of [m.home, m.away]) scored.set(n, (scored.get(n) || 0) + 1);
  const behind = new Map(g.r.map(r => [r[0], (scored.get(r[0]) || 0) - r[1]]));
  const fresh = [];
  for (const m of played.slice().sort((a, b) => when(b) - when(a)))
    if (behind.get(m.home) > 0 && behind.get(m.away) > 0) {
      fresh.push(m); behind.set(m.home, behind.get(m.home) - 1); behind.set(m.away, behind.get(m.away) - 1);
    }
  // A score phoned in but not yet confirmed can still change, so the race is
  // also run with those matches open again: a verdict that holds only on them
  // is marked as provisional rather than stated as settled.
  const pend = new Set(), unconf = fresh.filter(m => !m.of);
  for (const m of unconf) { pend.add(m.home); pend.add(m.away); }
  const fold = (ms, pl) => {
    const rs = new Map(g.r.map(r => [r[0], r.slice()]));
    const add = (n, f, a) => { const r = rs.get(n); r[1]++; r[5] += f; r[6] += a;
      if (f > a) { r[2]++; r[7] += 2; } else if (f === a) { r[3]++; r[7]++; } else r[4]++; };
    for (const m of ms) { add(m.home, m.hg, m.ag); add(m.away, m.ag, m.hg); }
    // Re-ordered by the same rules the race uses; where they cannot split two
    // sides, psmf.cz's own order stands.
    const r0 = g.r.map(r => rs.get(r[0])), T = tieBase(r0, pl, []);
    const at = new Map(r0.map((r, i) => [r[0], i]));
    return r0.slice().sort((p, q) => {
      if (p[7] !== q[7]) return q[7] - p[7];
      const tied = r0.map((r, i) => i).filter(i => r0[i][7] === p[7]);
      const v = tieCmp(T, tied, at.get(p[0]), at.get(q[0]), []);
      return v === 1 ? 1 : v === 0 ? -1 : at.get(p[0]) - at.get(q[0]);
    });
  };
  let open = null;
  if (unconf.length) {
    const lOff = left.concat(unconf.map(m => ({home: m.home, away: m.away, d: m.d})));
    lOff.played = played.filter(m => !unconf.includes(m));
    const rOff = fold(fresh.filter(m => m.of), lOff.played);
    const rc = groupRace(rOff, lOff);
    open = {n: lOff.length, at: new Map(rOff.map((r, i) => [r[0], [i + 1, rc.best[i], rc.worst[i]]]))};
  }
  if (fresh.length) g = {...g, r: fold(fresh, played)};
  const race = left.length ? groupRace(g.r, left) : null;
  const pos = new Map(g.r.map((r, i) => [r[0], i + 1]));
  const wi = whatIf(t, g, left, pos);
  const up = new Set(g.up), dn = new Set(g.dn);
  const lastUp = g.up.length ? Math.max(...g.up) : 0;
  const firstDn = g.dn.length ? Math.min(...g.dn) : N + 1;
  const third = g.t3 && N >= 3;
  const short = d => (d || '').replace(/\.\d{2}$/, '.');
  const TAGS = {up: 'postup jistý', upr: 'hraje o postup', dnr: 'hraje o záchranu', dn: 'sestupuje',
    t3: 'možná postoupí', upd: 'postupuje'};
  const X = q => ((q - 0.5) / N * 100).toFixed(2) + '%';
  const W = n => (n / N * 100).toFixed(2) + '%';
  const zones = (lastUp ? `<i class="zu" style="left:0;width:${W(lastUp)}"></i>` : '')
    + (third ? `<i class="zt" style="left:${W(2)};width:${W(1)}"></i>` : '')
    + (g.dn.length ? `<i class="zd" style="left:${W(firstDn - 1)};width:${W(N - firstDn + 1)}"></i>` : '');
  const rows = g.r.map((r, i) => {
    const [n, z, v, d, l, gf, ga, b] = r;
    const p = i + 1;
    const ded = b - (2 * v + d);
    const cls = [up.has(p) ? 'z-up' : dn.has(p) ? 'z-down' : third && p === 3 ? 'z-third' : '',
      n === t.name ? 'me' : '', (p === lastUp || p === firstDn - 1 || (third && p === 3)) && p < N ? 'cut' : ''].join(' ');
    const mine = left.filter(m => m.home === n || m.away === n);
    const lo = race ? race.best[i] : p, hi = race ? race.worst[i] : p;
    // Where it stands: sure of going up, sure of going down, or still playing
    // for one of them. A third that may go up across groups is never "sure".
    const stOf = (p, lo, hi, nl) => !nl
      ? (up.has(p) ? 'upd' : dn.has(p) ? 'dn' : third && p === 3 ? 't3' : '')
      : hi <= lastUp ? 'up' : lo >= firstDn ? 'dn'
      : lo === 1 && hi === N ? '' : lo <= lastUp || (third && lo <= 3) ? 'upr' : hi >= firstDn ? 'dnr' : '';
    const st = stOf(p, lo, hi, left.length);
    const firm = !open || ['', 'upr', 'dnr'].includes(st) || stOf(...open.at.get(n), open.n) === st;
    const rng = lo === hi ? `${lo}.` : `${lo}.–${hi}.`;
    const opp = kitByName.get(n.toLowerCase());
    return `<tr class="${cls}">
      <td class="pos">${p}.</td>
      <td><span class="tn">${n === t.name ? esc(n) : teamLink(n)}${opp ? kit(opp.sw, opp.kit) : ''}</span></td>
      <td class="num hx">${z}${pend.has(n) ? '<sup title="Včetně předběžného výsledku">*</sup>' : ''}</td><td class="num hx">${v}–${d}–${l}</td><td class="num b">${b}${ded ? `<sup title="Odečteno ${-ded} b.">&minus;${-ded}</sup>` : ''}</td>
      <td class="num sk">${gf}:${ga}</td>
      <td class="out">${st ? `<span class="st ${st}"${firm ? '' : ' title="Podle předběžných výsledků"'}>${TAGS[st]}${firm ? '' : '*'}</span>` : lo === 1 && hi === N ? '' : '<span class="st">—</span>'}${
        left.length ? `<span class="rng" title="Kde ještě může skončit">${rng}</span>` : ''}</td>
      ${left.length ? `<td><div class="rgbar${n === t.name ? ' me' : ''}">${zones}
        <b class="rspan ${hi <= lastUp ? 'up' : lo >= firstDn ? 'dn' : ''}" style="left:${X(lo)};width:${W(hi - lo)}"></b><b class="rdot" style="left:${X(p)}"></b></div></td>
      <td>${mine.length ? (() => {
        const ms = mine.slice().sort((a, b) => when(a) - when(b));
        const one = m => { const o = m.home === n ? m.away : m.home;
          return `<span><span class="when">${esc(short(m.d))}</span>${esc(o)}<span class="op">${pos.get(o)}.</span></span>`; };
        return `<div class="togo">${one(ms[0])}${ms.length > 1 ? `<span class="nx${i >= N / 2 ? ' up' : ''}" tabindex="0">+${ms.length - 1}<span class="pop">${ms.slice(1).map(one).join('')}</span></span>` : ''}</div>`;
      })() : '<span class="op">dohráno</span>'}</td>` : ''}
    </tr>`;
  }).join('');
  const axis = Array.from({length: N}, (_, i) => `<span${i % 2 ? ' class="ev"' : ''} style="left:${X(i + 1)}">${i + 1}</span>`).join('');
  const t3 = third && g.t3r ? ` Ze 3. míst postupují nejlepší ${g.t3} z ${g.t3r[1]} skupin — třetí této skupiny je teď ${g.t3r[0]}. (body, rozdíl skóre, góly).` : '';
  const upTxt = g.up.length ? `postupuje ${g.up.length === 1 ? '1.' : '1.–' + lastUp + '.'}${third ? ', 3. možná' : ''}` : 'nejvyšší liga';
  const dnTxt = g.dn.length ? `sestupuje ${g.dn.length === 1 ? g.dn[0] + '.' : firstDn + '.–' + Math.max(...g.dn) + '.'}` : 'nikdo nesestupuje';
  const togo = left.length ? `zbývá ${left.length} ${left.length === 1 ? 'zápas' : left.length < 5 ? 'zápasy' : 'zápasů'}` : 'dohráno';
  const legend = `<p class="gtleg"><span><i class="zu"></i>${upTxt}</span><span><i class="zd"></i>${dnTxt}</span><span>skupina ${esc(t.div)}, ${togo}</span>${pend.size
    ? '<span>* předběžné: počítá s výsledky, které ještě nepotvrdil rozhodčí</span>' : ''}</p>`;
  return {table: `${wi}<div class="scroll gt"><table>
      <thead><tr><th></th><th>Tým</th><th class="num hx">Z</th><th class="num hx">V–R–P</th><th class="num">B</th><th class="num sk">Skóre</th>
      <th title="Kde ještě může skončit podle všech možných výsledků zbývajících zápasů">Výhled</th>${left.length ? `<th class="track">Kde ještě může skončit<div class="rgax">${axis}</div></th><th>Zbývá</th>` : ''}</tr></thead>
      <tbody>${rows}</tbody></table></div>
    ${legend}
    <p class="nt">Výsledná tabulka z psmf.cz: při rovnosti bodů rozhodují vzájemné zápasy (SŘ čl. 10) a odečtené body už jsou v ní. Počty postupujících a sestupujících jsou z propozic na podzim 2026. Výhled zkouší všechny výsledky zbývajících zápasů (výhra, remíza, prohra): rozmezí a pruh ukazují, kde tým ještě může skončit, tečka je dnešní místo. Při rovnosti bodů rozhoduje minitabulka a pak rozdíl skóre; kde by rozhodovaly ještě nevstřelené góly, počítá se s oběma možnostmi.${t3}</p>`};
}

// A finished season's group, from docs/data/p-*/<season>.json, fetched when a
// reader picks it. The stripe is today's Propozice applied backwards; the last
// column is what really happened -- where each side played the next season --
// because sides turn promotion down, fold, or get moved, and no rule says so.
const pastCache = new Map();
const FAMILY = {Vet: 'veteranska-liga', Super: 'superveteranska-liga', Ultra: 'ultraveteranska-liga'};
function pastStem(t, code) {
  const tag = (t.div.match(/^(Vet|Super|Ultra) /) || [])[1];
  return `${code.slice(1)}-${FAMILY[tag] || 'hanspaulska-liga'}-${code[0] === 'p' ? 'podzim' : 'jaro'}`;
}
function pastFor(stem) {
  if (!pastCache.has(stem)) {
    pastCache.set(stem, fetch(`${PAST_DIR}/${stem}.json`)
      .then(r => { if (!r.ok) throw new Error(r.status); return r.json(); }));
  }
  return pastCache.get(stem);
}
const nextCode = c => c[0] === 'j' ? 'p' + c.slice(1) : 'j' + (+c.slice(1) + 1);

function pastTable(t, code, div, data) {
  const rows = (data.g || {})[div];
  if (!rows) return '<p class="empty">Tabulka této sezony chybí.</p>';
  const N = rows.length, lvl = level(div);
  const z = (data.z || {})[lvl] || [[], []];
  const up = new Set(z[0]), dn = new Set(z[1]);
  const lastUp = z[0].length ? Math.max(...z[0]) : 0;
  const firstDn = z[1].length ? Math.min(...z[1]) : N + 1;
  const third = z[2] && N >= 3;
  const slIdx = new Map(D.teams.map((x, i) => [x.sl, i]));
  let rose = 0, fell = 0, gone = 0;
  const body = rows.map((r, i) => {
    const [sl, n, pz, v, d, l, gf, ga, b, nx] = r;
    const p = i + 1, ded = b - (2 * v + d);
    const cls = [up.has(p) ? 'z-up' : dn.has(p) ? 'z-down' : third && p === 3 ? 'z-third' : '',
      sl === t.sl ? 'me' : '', (p === lastUp || p === firstDn - 1 || (third && p === 3)) && p < N ? 'cut' : ''].join(' ');
    const k = slIdx.get(sl);
    const name = sl === t.sl || k === undefined ? esc(n) : `<a href="#" class="tlink" data-i="${k}">${esc(n)}</a>`;
    let mv = '';
    if (nx === '') { mv = '<span class="st" title="Další sezonu v soutěži nehrál">nehrál</span>'; gone++; }
    else if (nx) {
      const l2 = level(nx), lab = esc(nx.toUpperCase());
      if (l2 < lvl) { mv = `<span class="st upd">↑ ${lab}</span>`; rose++; }
      else if (l2 > lvl) { mv = `<span class="st dn">↓ ${lab}</span>`; fell++; }
      else mv = `<span class="mvs">${lab}</span>`;
    }
    return `<tr class="${cls}">
      <td class="pos">${p}.</td><td><span class="tn">${name}</span></td>
      <td class="num hx">${pz}</td><td class="num hx">${v}–${d}–${l}</td>
      <td class="num b">${b}${ded ? `<sup title="Odečteno ${-ded} b.">&minus;${-ded}</sup>` : ''}</td>
      <td class="num sk">${gf}:${ga}</td><td class="out">${mv}</td></tr>`;
  }).join('');
  const nc = nextCode(code);
  const upTxt = z[0].length ? `podle dnešních propozic postupuje ${z[0].length === 1 ? '1.' : '1.–' + lastUp + '.'}${third ? ', 3. možná' : ''}` : 'nejvyšší liga';
  const dnTxt = z[1].length ? `sestupuje ${z[1].length === 1 ? z[1][0] + '.' : firstDn + '.–' + Math.max(...z[1]) + '.'}` : 'nikdo nesestupuje';
  const real = rows.some(r => r[9] !== null && r[9] !== undefined)
    ? `skutečně o ligu výš ${rose}, níž ${fell}${gone ? `, ${gone} další sezonu nehrál${gone > 1 ? 'o' : ''}` : ''}` : '';
  return `<div class="scroll gt"><table>
      <thead><tr><th></th><th>Tým</th><th class="num hx">Z</th><th class="num hx">V–R–P</th><th class="num">B</th><th class="num sk">Skóre</th>
      <th title="Kde tým hrál v další sezoně">${esc(seasonName(nc))}</th></tr></thead>
      <tbody>${body}</tbody></table></div>
    <p class="gtleg"><span><i class="zu"></i>${upTxt}</span><span><i class="zd"></i>${dnTxt}</span><span>skupina ${esc(div.toUpperCase())}, ${esc(seasonName(code))}${real ? ' · ' + real : ''}</span></p>
    <p class="nt">Konečná tabulka z psmf.cz, odečtené body už jsou v ní. Pruh u místa je podle dnešních propozic, tehdy mohla pravidla být trochu jiná. Poslední sloupec ukazuje, co se opravdu stalo: ve které skupině tým hrál další sezonu. Týmy se postupu vzdávají, končí nebo je liga přesune, a to žádná tabulka neřekne.</p>`;
}

// The Tabulka tab's own season: this one by default, any finished one the
// team played in on demand. In the URL as ?sezona=p2025, replaced rather than
// pushed, like the tab itself.
function seasonPicker(t, cr) {
  const box = document.getElementById('sezpick');
  if (!box) return;
  const past = cr.filter(c => c[2] && c[0] !== NOW_SEASON).reverse();
  if (!past.length) return;
  box.innerHTML = `Sezona <select id="sezsel" aria-label="Sezona">
      <option value="">letos · ${esc(t.div)}</option>
      ${past.map(c => `<option value="${c[0]}|${c[1]}">${esc(seasonName(c[0]))} · ${esc(c[1].toUpperCase())} · ${c[2]}. místo</option>`).join('')}
    </select>`;
  box.hidden = false;
  const sel = document.getElementById('sezsel');
  const now = document.getElementById('gtnow'), then = document.getElementById('gtpast');
  const show = v => {
    if (!v) { now.hidden = false; then.hidden = true; return; }
    const [code, div] = v.split('|');
    then.innerHTML = '<p class="nt">Načítám…</p>';
    now.hidden = true; then.hidden = false;
    pastFor(pastStem(t, code)).then(data => {
      if (sel.value === v) then.innerHTML = pastTable(t, code, div, data);
    }).catch(() => { then.innerHTML = '<p class="empty">Tabulku se nepodařilo načíst.</p>'; });
  };
  sel.addEventListener('change', () => {
    show(sel.value);
    try {
      const u = new URL(location.href);
      if (sel.value) u.searchParams.set('sezona', sel.value.split('|')[0]);
      else u.searchParams.delete('sezona');
      history.replaceState(null, '', u);
    } catch (e) { }
  });
  try {
    const q = new URLSearchParams(location.search).get('sezona');
    const opt = q && [...sel.options].find(o => o.value.startsWith(q + '|'));
    if (opt) { sel.value = opt.value; show(opt.value); }
  } catch (e) { }
}

function bioLine(t) {
  const b = t.bio;
  if (!b) return '';
  // Everything here is what psmf.cz's own records say, and they begin in jaro
  // 2007 under whatever name the side had then. A club that renamed itself
  // reads as a new team, and anything before 2007 -- a start in 1981, a title
  // in the nineties -- is out of sight. So the paragraph says where its
  // knowledge stops instead of passing a slug's first season off as a club's.
  const said = [b.cap
    ? `Hraje přinejmenším od jara 2007, odkud sahají záznamy psmf.cz${
        b.gap ? ', s přestávkou' : ''}, letos nejméně ${b.n}. sezonu.`
    : b.n === 1 ? 'V záznamech psmf.cz (od jara 2007) je pod tímto názvem letos poprvé.'
    : `V záznamech psmf.cz (od jara 2007) je pod tímto názvem od ${seasonFrom(b.od)}${
        b.gap ? ', s přestávkou' : ''}, letos ${b.n}. sezonu (počítáno jaro i podzim).`];
  if (b.rn) said.push(`Začal ale rovnou ${b.rn >= 2 && b.rn <= 4 ? 've' : 'v'} ${b.rn}. lize, kde nováčci obvykle nezačínají, takže nejspíš dřív hrál pod jiným názvem.`);
  if (b.ea) said.push(`Stejný název je v záznamech už od ${seasonFrom(b.ea)}, pak se na několik let ztratil.`);
  const when = c => c === NOW_SEASON ? 'letos' : 'naposledy ' + seasonName(c);
  // League first, place second: fourth in the 6th is a better season than third
  // in the 7th. Worded as the league played, then the place in it, because
  // "nejvýš skončil 11." read as nonsense to the people it was about.
  const fin = g => `${seasonName(g[3])}, ${g[1]}. z ${g[2]}`;
  if (b.ch) {
    const comp = /^Vet /.test(t.div) ? 'Veteránskou ligu' : /^Super /.test(t.div)
      ? 'Superveteránskou ligu' : /^Ultra /.test(t.div) ? 'Ultraveteránskou ligu'
      : 'Hanspaulskou ligu';
    said.push(b.ch[0] === 1 ? `Vyhrál 1. ligu, tedy celou ${comp} (${seasonName(b.ch[1])}).`
      : `Vyhrál 1. ligu, tedy celou ${comp}, ${b.ch[0]}&times;, naposledy ${seasonName(b.ch[1])}.`);
  }
  if (b.top && b.ch) {
    if (b.bot[0] > 1) said.push(`Nejníž hrál ${b.bot[0]}. ligu (${fin(b.bot)}).`);
    if (b.won) said.push(`Skupinu nižší ligy vyhrál ${b.won[0] === 1 ? 'jednou'
      : b.won[0] + '&times;, naposledy'} ${b.won[0] === 1 ? '(' + seasonName(b.won[1]) + ')'
      : seasonName(b.won[1])}.`);
  } else if (b.top) {
    if (b.top[3] === b.bot[3]) said.push(`Hrál ${b.top[0]}. ligu (${fin(b.top)}).`);
    else if (b.top[0] === b.bot[0]) said.push(
      `Celou dobu ${b.top[0]}. liga, nejlépe ${b.top[1]}. z ${b.top[2]} (${seasonName(b.top[3])}).`);
    else said.push(`Nejvýš hrál ${b.top[0]}. ligu (${fin(b.top)}), nejníž ${b.bot[0]}. ligu (${fin(b.bot)}).`);
    if (b.won) {
      said.push(b.won[0] === 1 ? `Skupinu vyhrál jednou (${seasonName(b.won[1])}).`
        : `Skupinu vyhrál ${b.won[0]}&times;, naposledy ${seasonName(b.won[1])}.`);
    }
  } else if (b.n > 1) {
    said.push(b.lo
      ? `Nejvýš ${b.hi[0]}. liga (${when(b.hi[1])}), nejníž ${b.lo[0]}. liga (${when(b.lo[1])}).`
      : `Celou dobu v ${b.hi[0]}. lize.`);
  }
  if (b.pv) {
    // "7-G", "Vet 3-B", "Ultra 1-A" -- the tag carries no digits, so the first
    // number in the label is always the league.
    const m = /(\d+)/.exec(t.div);
    const d = m ? b.pv[0] - +m[1] : 0;
    const c = b.pv[1];
    if (d) said.push(`Letos ${leagues(Math.abs(d))} ${d > 0 ? 'výš' : 'níž'} než na ${
      c[0] === 'p' ? 'podzim' : 'jaře'} ${c.slice(1)}.`);
  }
  return `<p class="bio">${said.join(' ')}</p>`;
}

function h2hChip(f) {
  if (!HIST_DIR || !f.hh) return '';
  return `<button type="button" class="h2h" data-opp="${esc(f.o)}"
    title="Vzájemné zápasy — výhry, remízy, prohry">${f.hh[0]}\u2013${f.hh[1]}\u2013${f.hh[2]}</button>`;
}

function histBox(title, inner) {
  return `<div class="progbox">
      <header><h3>${title}</h3>
        <button type="button" class="x" value="cancel" aria-label="Zavřít">&times;</button></header>
      ${inner}
    </div>`;
}

// ---- sixteen years in one block ---------------------------------------------
// Only for teams scraped with --detail: the line-ups, the scorers and the
// referee's man of the match. It arrives in the same file as the head-to-heads
// and is drawn once it does, so the fixtures are never waiting on it.
// ---- where a team has been ---------------------------------------------------
// "7-g" -> 7, and "Vet 3-B" would do the same: the tag carries no digits.
const level = d => +/(\d+)/.exec(d)[1];

// One season as the readout under the chart. Everything the division table had.
function seasonText(c) {
  const [code, div, place, of, pz, w, dr, l, score, pts] = c;
  const where = `${seasonName(code)} · ${div.toUpperCase()}`;
  return place
    ? `${where} · ${place}. z ${of} · ${pz} zápasů · ${w}\u2013${dr}\u2013${l} · ${score} · ${pts} b.`
    : `${where} · ${code === NOW_SEASON ? 'zatím bez tabulky' : 'bez tabulky'}`;
}

// The line is the league, season by season, 1 at the top; the dots are where
// they finished in it. The league is always known -- it is in data/archive --
// so the line is unbroken even where no table was read and the dot is hollow.
function careerLine(cr) {
  const W = 660, H = 186, L = 62, T = 18, B = 26;
  const lvls = cr.map(c => level(c[1]));
  const lo = Math.min(...lvls), hi = Math.max(...lvls), span = hi - lo;
  const x = i => L + i * (W - L - 8) / Math.max(1, cr.length - 1);
  const y = l => span ? T + (l - lo) * (H - T - B) / span : (T + H - B) / 2;
  const grid = [];
  for (let l = lo; l <= hi; l++) {
    grid.push(`<line x1="${L - 8}" y1="${y(l).toFixed(1)}" x2="${W}" y2="${y(l).toFixed(1)}"
      stroke="var(--rule)"/><text x="${L - 14}" y="${(y(l) + 4).toFixed(1)}" text-anchor="end"
      fill="var(--faint)" class="mono lab">${l}. liga</text>`);
  }
  const path = cr.map((c, i) =>
    `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(level(c[1])).toFixed(1)}`).join(' ');
  const dots = cr.map((c, i) => {
    const lvl = level(c[1]), place = c[2], of = c[3];
    const col = !place ? '' : place === 1 ? 'var(--accent)' : place <= 3 ? 'var(--home)'
      : place === of ? 'var(--away)' : 'var(--muted)';
    const cx = x(i).toFixed(1), cy = y(lvl).toFixed(1), t = esc(seasonText(c));
    // A second, invisible circle carries the pointer: a 4.5px dot is nothing to
    // aim at with a thumb, and the readout has to work by tap as well as hover.
    return `<circle class="dot" data-s="${c[0]}" cx="${cx}" cy="${cy}" r="${place ? 4.5 : 3}"
        fill="${place ? col : 'var(--surface)'}"${place ? '' :
        ' stroke="var(--muted)" stroke-width="1.5"'}></circle>
      ${place ? `<text x="${cx}" y="${(+cy - 10).toFixed(1)}" text-anchor="middle"
        class="mono lab pl" data-s="${c[0]}">${place}.</text>` : ''}
      <circle class="hit" cx="${cx}" cy="${cy}" r="13" fill="transparent"
        data-t="${t}"><title>${t}</title></circle>`;
  }).join('');
  // Six or so year labels, evenly spaced, whatever the length of the career, and
  // sitting on the chart itself rather than in a strip under it. They are drawn
  // before the line and stroked in the page's own background, so where the line
  // runs along the floor the label stays readable and the line stays unbroken.
  const step = Math.max(1, Math.ceil(cr.length / 7));
  const ticks = cr.map((c, i) => i % step ? '' :
    `<text x="${x(i).toFixed(1)}" y="${H - 4}" fill="var(--faint)"
      text-anchor="middle" class="mono lab">${c[0].slice(1)}</text>`).join('');
  return `<div class="crscroll"><div class="crwrap" id="crwrap">
      <svg class="career" viewBox="0 0 ${W} ${H}" role="img"
        aria-label="Ligová úroveň a umístění po sezonách">${grid.join('')}${ticks}
        <path d="${path}" fill="none" stroke="var(--muted)" stroke-width="1.5" opacity=".55"/>
        ${dots}</svg>
      <span class="crtip" id="crtip" hidden></span></div></div>
    <p class="legend"><span><i style="background:var(--accent)"></i>vyhráli skupinu</span>
      <span><i style="background:var(--home)"></i>do třetího místa</span>
      <span><i style="background:var(--away)"></i>poslední</span>
      <span><i style="background:var(--muted)"></i>jinde</span></p>
    <p class="nt">Každý bod je sezona &mdash; najeďte na něj nebo na něj klepněte.${cr.some(c => !c[2] && c[0] !== NOW_SEASON)
      ? ' Za jaro 2020 PSMF žádné tabulky nezveřejnil a ten ročník se nepostupovalo ani nesestupovalo.'
      : ''}</p>`;
}

// A goalkeeper's glove: three fingers, a palm and a thumb. Drawn rather than
// written because the word was as wide as some of the names it followed.
const GLOVE = `<svg class="glove" viewBox="0 0 24 24" width="16" height="16"
    role="img" aria-label="gólman"><title>gólman</title>
    <path fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"
      stroke-linejoin="round" d="M8.2 11V6.2a1.5 1.5 0 0 1 3 0V10m0-.6V4.4a1.5 1.5 0 0
      1 3 0V10m0-2.9a1.5 1.5 0 0 1 3 0V14c0 3.1-2.1 5.4-4.9 5.4S8.2 17.1 8.2 14v-2.4
      L6.4 9.8a1.4 1.4 0 0 0-2 2l2.6 3.1"/></svg>`;

// A career total is a poor answer to "who plays now" when a team is on its
// fourth generation, so the block adds up whichever seasons are asked for. The
// data arrives per season; everything below is the sum of a slice of it.
function squadSum(sq, codes) {
  const t = { n: 0, w: 0, d: 0, l: 0, gf: 0, ga: 0, big: null, bad: null };
  const app = new Map();
  codes.forEach(c => {
    const r = sq.rc[c];
    if (!r) return;
    t.n += r[0]; t.w += r[1]; t.d += r[2]; t.l += r[3]; t.gf += r[4]; t.ga += r[5];
    const better = (a, b) => !a || b[0] - b[1] > a[0] - a[1];
    if (better(t.big, sq.bg[c])) t.big = sq.bg[c].concat(c);
    if (!t.bad || sq.bd[c][0] - sq.bd[c][1] < t.bad[0] - t.bad[1]) t.bad = sq.bd[c].concat(c);
    (sq.by[c] || []).forEach(([i, ap, g, best, gk, cap]) => {
      const p = app.get(i) || [i, 0, 0, 0, 0, 0, null, null];
      p[1] += ap; p[2] += g; p[3] += best; p[4] += gk; p[5] += cap;
      p[6] = p[6] || c;                    // first of the chosen seasons
      p[7] = c;                            // and the last
      app.set(i, p);
    });
  });
  // psmf.cz books an own goal to a player called OG, who is on no team sheet
  // anywhere. Anyone with no appearance at all is that, not a squad member --
  // but the goals still happened, so they are counted and said out loud.
  t.og = 0;
  t.p = [...app.values()].filter(p => p[1] || !(t.og += p[2]))
    .sort((a, b) => b[1] - a[1] || b[2] - a[2]);
  return t;
}

// Which column the table is sorted by, and which way. Names read forwards,
// everything else backwards: nobody opens a squad list wanting the fewest
// appearances first.
const SORTKEY = { nm: 0, ap: 1, g: 2, st: 3, gk: 4, ss: 6 };
const seasonKey = c => c.slice(1) + (c[0] === 'p' ? '1' : '0');

function squadSort(sq, rows, by, dir) {
  const k = SORTKEY[by];
  // By surname: psmf.cz writes "Jméno Příjmení", and a squad list read by first
  // name is a list nobody scans.
  const surname = n => n.slice(n.lastIndexOf(' ') + 1) + ' ' + n;
  const val = r => by === 'nm' ? surname(sq.nm[r[0]]) : by === 'ss' ? seasonKey(r[6]) : r[k];
  return [...rows].sort((a, b) => {
    const x = val(a), y = val(b);
    const c = typeof x === 'string' ? x.localeCompare(y, 'cs') : x - y;
    // Appearances break every tie, so equal counts do not come out shuffled.
    return (c || a[1] - b[1]) * dir;
  });
}

function squadBlock(sq, name, from, to, by, dir) {
  const codes = squadCodes(sq, from, to);
  const t = squadSum(sq, codes);
  const head = (k, label, title) =>
    `<th${title ? ` title="${title}"` : ''}><button type="button" class="sortby"
      data-k="${k}"${by === k ? ' aria-sort="1"' : ''}>${label}${
      by === k ? (dir < 0 ? ' &darr;' : ' &uarr;') : ''}</button></th>`;
  // Keeping goal and the armband are marks rather than columns: each is one or
  // two people for years at a time, and a column of blanks says less than a
  // glove beside a name. Half a player's matches in goal makes him the keeper;
  // the five-match floor keeps a stand-in out of a narrow season range.
  const rows = squadSort(sq, t.p, by, dir).map(([i, ap, g, best, gk, cap, from, to]) => `<tr>
    <td><div class="cell"><span class="oname">${esc(sq.nm[i])}</span>${
      gk >= 5 && gk * 2 >= ap ? GLOVE : ''}${
      cap >= 5 && cap * 5 >= ap ? '<span class="capt" title="kapitán">C</span>' : ''}</div></td>
    <td class="num">${ap}</td><td class="num">${g || ''}</td><td class="num">${best || ''}</td>
    <td class="num">${gk || ''}</td>
    <td class="dim"><button type="button" class="span" data-a="${from}" data-b="${to}"
      title="Zúžit na sezony tohoto hráče">${esc(from === to ? seasonName(from)
      : seasonName(from) + ' – ' + seasonName(to))}</button></td></tr>`).join('');
  const ex = (x, what) => x
    ? `<div class="stat"><b>${x[0]}:${x[1]}</b><span>${what} &middot; ${esc(x[2])},
        ${esc(seasonName(x[3]))}</span></div>` : '';
  return `<div class="stats">
      <div class="stat"><b>${t.n}</b><span>Odehraných zápasů</span></div>
      <div class="stat"><b class="long">${t.w}&ndash;${t.d}&ndash;${t.l}</b><span>Bilance</span></div>
      <div class="stat"><b>${t.gf}:${t.ga}</b><span>Skóre</span></div>
      ${ex(t.big, 'Nejvyšší výhra')}${ex(t.bad, 'Nejvyšší prohra')}
    </div>
    <p class="bio">${t.p.length} hráčů v sestavách, které rozhodčí zapsali.${
      t.og ? ` Dalších ${t.og} gólů si dali soupeři sami.` : ''}
      Hvězda je zápas, ve kterém rozhodčí označil hráče za nejlepšího na hřišti.</p>
    ${squadPicker(sq, from, to)}
    <div class="scroll"><table>
      <thead><tr>${head('nm', 'Hráč')}${head('ap', 'Zápasů')}${head('g', 'Gólů')}
      ${head('st', 'Hvězda', 'kolikrát ho rozhodčí označil za nejlepšího hráče zápasu')}
      ${head('gk', 'V bráně', 'zápasy, ve kterých chytal')}
      ${head('ss', 'Sezony')}</tr></thead>
      <tbody>${rows}</tbody></table></div>`;
}

// The filter is a range of seasons, from one to another, because the useful
// questions are "kdo hraje teď" and "jak to bylo tehdy" and neither is a single
// season. It opens on the whole history, which is the same answer as before.
function squadPicker(sq, from, to) {
  const opts = sel => [...sq.ss].reverse().map(c =>
    `<option value="${c}"${c === sel ? ' selected' : ''}>${esc(seasonName(c))}</option>`).join('');
  return `<span class="sqpick">Sezony
    <select id="sqfrom" aria-label="od sezony">${opts(from)}</select>
    <i>&ndash;</i>
    <select id="sqto" aria-label="do sezony">${opts(to)}</select></span>`;
}

function squadCodes(sq, from, to) {
  const a = sq.ss.indexOf(from), b = sq.ss.indexOf(to);
  // A season we do not know is the whole history, not an empty table -- and
  // either end may be the later one, so the pair is sorted rather than trusted.
  if (a < 0 || b < 0) return sq.ss;
  return sq.ss.slice(Math.min(a, b), Math.max(a, b) + 1);
}

// The chart says which seasons are being counted, so the two read as one thing.
function markRange(codes) {
  const want = new Set(codes);
  document.querySelectorAll('.career .dot, .career .pl').forEach(el => {
    el.classList.toggle('out', !want.has(el.dataset.s));
  });
}

function openHistory(t, name) {
  const dlg = document.getElementById('prog');
  const title = `${esc(t.name)} &ndash; ${esc(name)}`;
  dlg.setAttribute('aria-label', 'Vzájemné zápasy');
  dlg.innerHTML = histBox(title,
    '<p class="loading"><span class="sp" aria-hidden="true"></span>Načítám zápasy&hellip;</p>');
  if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
  histFor(t).then(data => {
    const list = (data.o || {})[name] || [];
    const r = tally(list);
    const items = list.map(m => {
      const cls = m.r === 'W' ? 'win' : m.r === 'L' ? 'loss' : 'draw';
      const half = m.hf ? (m.h ? m.hf : ourWay(m.hf)) : '';
      return `<li>
        <div class="hline"><span class="res ${cls}">${esc(m.h ? m.s : ourWay(m.s))}</span>
          ${half ? `<span class="hf">(${esc(half)})</span>` : ''}
          <span class="who">${m.h ? 'doma' : 'venku'} &middot; ${esc(m.l)}</span>
          <span class="meta2"><i>${esc(dmy(m.d))}</i><code>${esc(m.v)}</code></span></div>
        ${m.w ? `<p class="rep">${esc(m.w)}</p>` : ''}
        ${m.ref ? `<p class="ref">${esc(m.ref)}</p>` : ''}</li>`;
    }).join('');
    dlg.innerHTML = histBox(title,
      `<p class="hsum">${list.length}&times; &middot; ${r.w}&ndash;${r.d}&ndash;${r.l}
         &middot; skóre ${r.gf}:${r.ga} &middot; skóre je vždy z pohledu ${esc(t.name)}</p>
       <ul class="hist">${items}</ul>`);
  }).catch(err => {
    console.error('history:', err);
    dlg.innerHTML = histBox(title, '<p class="empty">Vzájemné zápasy se nepodařilo načíst.</p>');
  });
}

// ---- calendar export -------------------------------------------------------
// Times are written without a zone, on purpose. Every match is in Prague, and a
// floating time means 19:15 stays 19:15 whatever the calendar's own zone is and
// across the October clock change, which a UTC stamp would get wrong by an hour
// for half the season.
const SLOT_MIN = 75;                 // the league's slot: 19:15, 20:30, 21:45...

function icsEscape(s) {
  return String(s).replace(/\\/g, '\\\\').replace(/[;,]/g, m => '\\' + m)
    .replace(/\r?\n/g, '\\n');
}
// RFC 5545 wants lines folded at 75 octets, continued with a leading space.
function icsFold(line) {
  // Count octets, not characters: every Czech diacritic is two of them, and
  // counting characters left a third of the lines over the limit.
  const enc = new TextEncoder();
  if (enc.encode(line).length <= 73) return line;
  const out = [];
  let cur = '', n = 0;
  for (const ch of line) {
    const b = enc.encode(ch).length;
    if (n + b > 73) { out.push(cur); cur = ''; n = 0; }
    cur += ch; n += b;
  }
  out.push(cur);
  return out.join('\r\n ');            // a continuation is 1 + 73 octets
}

// A UID must stay the same across exports, so re-importing updates an event
// rather than duplicating it -- and must be plain ASCII to survive the trip.
function asciiId(s) {
  return String(s).toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
}

function icsDate(d, t) {
  // "Čt 1.10.26" + "20:30" -> 20261001T203000
  const m = /(\d{1,2})\.(\d{1,2})\.(\d{2,4})/.exec(d || '');
  const hm = /(\d{1,2}):(\d{2})/.exec(t || '');
  if (!m || !hm) return null;
  const yr = m[3].length === 2 ? 2000 + +m[3] : +m[3];
  const p = n => String(n).padStart(2, '0');
  return { start: new Date(yr, +m[2] - 1, +m[1], +hm[1], +hm[2]),
           fmt(dt) { return `${dt.getFullYear()}${p(dt.getMonth() + 1)}${p(dt.getDate())}` +
                            `T${p(dt.getHours())}${p(dt.getMinutes())}00`; } };
}

function icsFor(t) {
  const now = new Date();
  const p = n => String(n).padStart(2, '0');
  const stamp = `${now.getUTCFullYear()}${p(now.getUTCMonth() + 1)}${p(now.getUTCDate())}` +
    `T${p(now.getUTCHours())}${p(now.getUTCMinutes())}${p(now.getUTCSeconds())}Z`;
  const lines = ['BEGIN:VCALENDAR', 'VERSION:2.0',
    'PRODID:-//psmf-pitches//Rozpis zapasu//CS', 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH',
    `X-WR-CALNAME:${icsEscape(t.name + ' — PSMF podzim 2026')}`];

  t.fx.forEach(f => {
    const when = icsDate(f.d, f.t);
    if (!when) return;
    const end = new Date(when.start.getTime() + SLOT_MIN * 60000);
    const v = D.venues[f.c];
    const opp = kitByName.get((f.o || '').toLowerCase());
    const warn = !f.h && opp && clashes(t.sh, opp.sh);
    const title = f.h ? `${t.name} – ${f.o}` : `${f.o} – ${t.name}`;
    const desc = [
      `${f.r}. kolo, ${f.h ? 'doma' : 'venku'}`,
      v ? `Hřiště ${v.l} × ${v.w} m (${v.area} m²)` : null,
      v && v.boots ? (v.bootsText || `Obuv: ${v.boots}`) : null,
      warn ? 'Barvy dresů se kryjí a hrajeme venku — do trik.' : null,
      opp && opp.kit ? `Dres soupeře: ${opp.kit}` : null,
      v ? `Mapa: ${mapHref(v)}` : null,
    ].filter(Boolean).join('\n');

    lines.push('BEGIN:VEVENT',
      `UID:${asciiId(`${f.r}-${f.c}-${f.d}-${t.name}`)}@psmf-pitches`,
      `DTSTAMP:${stamp}`,
      `DTSTART:${when.fmt(when.start)}`,
      `DTEND:${when.fmt(end)}`,
      `SUMMARY:${icsEscape(title)}`,
      `LOCATION:${icsEscape(v ? [v.venue, v.addr].filter(Boolean).join(', ') : f.c)}`,
      `DESCRIPTION:${icsEscape(desc)}`,
      'END:VEVENT');
  });
  lines.push('END:VCALENDAR');
  return lines.map(icsFold).join('\r\n') + '\r\n';
}

function downloadIcs(t) {
  const name = 'psmf-' + t.name.toLowerCase().normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '') + '-podzim-2026.ics';
  const blob = new Blob([icsFor(t)], { type: 'text/calendar;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

let shown = null;                     // what renderTeam last drew

function renderTeam(i) {
  shown = i;
  const host = document.getElementById('team');
  const t = i == null ? null : D.teams[i];
  if (!t) { host.innerHTML = ''; return; }

  let warnings = 0;
  const rows = t.fx.map(f => {
    const v = D.venues[f.c];
    const opp = kitByName.get((f.o || '').toLowerCase());
    // we change when the colours clash and we are the visiting side
    const warn = !f.h && opp && clashes(t.sh, opp.sh);
    if (warn) warnings++;
    // Both of these are a row of small things -- name, shirt, balance, warning;
    // pin, ground, code, programme -- and laid out as inline text they sat on
    // the baseline at four different heights and wrapped between any two of
    // them. A flex line keeps them on one centre and breaks only where it must.
    return `<tr${warn ? ' class="warn"' : ''}>
      <td class="num">${f.r}</td>
      <td class="date">${esc(f.d)}<span class="t">${esc(f.t)}</span></td>
      <td class="num">${resultTag(f)}</td>
      <td><div class="cell"><span class="oname">${teamLink(f.o)}</span>${
        opp ? kit(opp.sw, opp.kit) : ''}${h2hChip(f)}${warn
        ? '<span class="clash" title="Barvy se kryjí a hrajeme venku">do trik</span>' : ''}</div></td>
      <td><div class="cell ground"><span class="gname">${v ? mapLink(v, 'lead') : ''}${
        v ? esc(v.venue) : ''}</span><code>${esc(f.c)}</code>${programmeChip(f, t)}</div></td>
      <td class="dim">${v ? v.l + ' &times; ' + v.w : '<span class="conf">nezměřeno</span>'}</td>
      <td>${v ? bootsTag(v) : ''}</td>
    </tr>`;
  }).join('');

  const codes = [];
  t.fx.forEach(f => { if (D.venues[f.c] && !codes.includes(f.c)) codes.push(f.c); });
  codes.sort((a, b) => D.venues[b].area - D.venues[a].area);
  const cards = codes.map(c => {
    const at = t.fx.filter(f => f.c === c)
      .map(f => `${f.r}. kolo ${f.h ? 'doma' : 'venku'} s ${esc(f.o)}`).join(', ');
    return card(D.venues[c], `<p class="fx">${at}</p>`);
  }).join('');

  const prov = t.fx.filter(f => f.s && !f.of).length;
  const met = new Set(t.fx.filter(f => f.hh).map(f => f.o)).size;
  let w = 0, d = 0, l = 0;
  t.fx.forEach(f => { const o = outcome(f); if (o === 'win') w++; else if (o === 'draw') d++; else if (o === 'loss') l++; });
  const played = w + d + l;
  const areas = codes.map(c => D.venues[c].area);
  const missing = t.fx.filter(f => !D.venues[f.c]).length;
  const ratio = areas.length ? (Math.max(...areas) / Math.min(...areas)).toFixed(1) + '×' : '—';
  // The fixtures first. The numbers above them are about the grounds, so they
  // belong with the grounds -- and they were the first thing a reader saw after
  // picking a team, which is not what anybody picked a team for.
  // Where the team is on psmf.cz: the source of everything in the table, and
  // the only place a reader can check it or see what we leave out.
  const psmf = t.u ? 'https://www.psmf.cz' + t.u : '';
  const gb = groupBlock(t);
  const table = gb && gb.table;
  let tab = 'r';
  try {
    const q = new URLSearchParams(location.search).get('tab');
    tab = (q === 'tabulka' || q === 'umisteni') && table ? 't' : 'r';
  } catch (e) { }
  const tabs = table ? `<div class="tabs" role="tablist">
        <button type="button" role="tab" data-tab="r" aria-selected="${tab === 'r'}">Rozpis</button>
        <button type="button" role="tab" data-tab="t" aria-selected="${tab === 't'}">Tabulka</button></div>` : '';
  host.innerHTML = `
    <hr class="rule">
    <div class="h2row">
      <h2>${esc(t.name)}${kit(t.sw, t.kit)} &middot; ${esc(t.div)}${table ? '' : ' &middot; rozpis zápasů'}</h2>
      <div class="btns">${psmf ? `<a class="ics" href="${esc(psmf)}" target="_blank" rel="noopener">Tým na psmf.cz ↗</a>` : ''}
      <button type="button" class="ics" id="ics">Stáhnout do kalendáře (.ics)</button></div>
    </div>
    ${bioLine(t)}
    ${tabs}
    ${table ? `<div class="tabpane" data-pane="t"${tab === 't' ? '' : ' hidden'}><div class="sqpick sezpick" id="sezpick" hidden></div><div id="gtnow">${table}</div><div id="gtpast" hidden></div></div>` : ''}
    <div class="tabpane" data-pane="r"${tab === 'r' ? '' : ' hidden'}>
    <div class="scroll"><table>
      <thead><tr><th>K</th><th>Datum</th>
      <th title="Góly vybraného týmu první, ať se hraje doma nebo venku">Výsledek</th>
      <th>Soupeř</th><th>Hřiště</th><th>Rozměr</th><th>Obuv</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
    ${prov ? `<p class="nt">${prov}&times; je výsledek označený hvězdičkou předběžný — hlásí ho hráč a rozhodčí ho ještě může opravit.</p>` : ''}
    ${met ? `<p class="nt">S ${met} z nich se tento tým už potkal — číslo u jména je vzájemná bilance z minulých sezon, po kliknutí se rozbalí výsledky a co k nim napsal rozhodčí.</p>` : ''}
    ${warnings ? `<p class="nt">${warnings}&times; se barvy dresů kryjí se soupeřem a hrajeme venku — jdeme do trik.</p>` : ''}
    ${missing ? `<p class="nt">${missing}&times; se hraje na hřišti bez měření — hala, nebo kód, který adresář PSMF nevede.</p>` : ''}
    </div>
    <div id="past"></div>
    <hr class="rule">
    <div class="stats">
      <div class="stat"><b>${t.fx.length}</b><span>Zápasů</span></div>
      ${played ? `<div class="stat"><b class="long">${w}&ndash;${d}&ndash;${l}</b><span>Bilance</span></div>` : ''}
      <div class="stat"><b>${codes.length}</b><span>Různých hřišť</span></div>
      <div class="stat"><b>${areas.length ? Math.min(...areas) + ' m²' : '—'}</b><span>Nejmenší</span></div>
      <div class="stat"><b>${areas.length ? Math.max(...areas) + ' m²' : '—'}</b><span>Největší</span></div>
      <div class="stat"><b>${ratio}</b><span>Největší ÷ nejmenší</span></div>
    </div>
    <div class="h2row">
      <h2>Hřiště tohoto týmu &middot; od největšího</h2>
      <a class="ics" href="hriste/">Všechna hřiště v adresáři</a>
    </div>
    <div class="grid">${cards || '<p class="empty">Pro tento tým nejsou změřená hřiště.</p>'}</div>`;
  const btn = document.getElementById('ics');
  if (btn) btn.addEventListener('click', () => downloadIcs(t));
  // A tab is a view of the same team, not a new place: it replaces the URL
  // rather than pushing, so Back still goes to the previous team.
  host.querySelectorAll('.tabs button').forEach(b => b.addEventListener('click', () => {
    const k = b.dataset.tab;
    host.querySelectorAll('.tabs button').forEach(x => x.setAttribute('aria-selected', x === b));
    host.querySelectorAll('.tabpane').forEach(x => { x.hidden = x.dataset.pane !== k; });
    try {
      const u = new URL(location.href);
      if (k === 'r') u.searchParams.delete('tab');
      else u.searchParams.set('tab', 'tabulka');
      history.replaceState(null, '', u);
    } catch (e) { }
  }));

  // The career line and the squad live in the same fetched file, so they are
  // drawn together, after the fixtures are already on screen.
  if (t.sq || t.bio) {
    const box = document.getElementById('past');
    histFor(t).then(data => {
      if (shown === i && table && data.cr && PAST_DIR) seasonPicker(t, data.cr);
      if (shown !== i || (!data.cr && !data.sq)) return;
      const head = `<hr class="rule"><h2>${esc(t.name)} &middot; ${
        'historie'}</h2>`;
      box.innerHTML = head + (data.cr ? careerLine(data.cr) : '')
        + (data.sq ? '<div id="sqbox"></div>' : '');
      if (!data.sq) return;
      // Redraw only the numbers, the picker and the table: re-rendering the
      // chart would throw away the tooltip and scroll it back to the start. The
      // range lives here rather than in the DOM, because the selects are part
      // of what gets redrawn.
      let from = data.sq.ss[0], to = data.sq.ss[data.sq.ss.length - 1];
      let by = 'ap', dir = -1;
      const apply = () => {
        document.getElementById('sqbox').innerHTML =
          squadBlock(data.sq, t.name, from, to, by, dir);
        markRange(squadCodes(data.sq, from, to));
        const f = document.getElementById('sqfrom'), o = document.getElementById('sqto');
        f.addEventListener('change', () => { from = f.value; apply(); });
        o.addEventListener('change', () => { to = o.value; apply(); });
        // A player's first and last season are the range you want when you are
        // looking at him, so the cell that names them sets it.
        document.querySelectorAll('#sqbox .span').forEach(b => {
          b.addEventListener('click', () => {
            from = b.dataset.a; to = b.dataset.b; apply();
          });
        });
        document.querySelectorAll('#sqbox .sortby').forEach(b => {
          b.addEventListener('click', () => {
            // Same column again turns it round; a new one starts the way that
            // column is worth reading -- names up, counts down.
            if (b.dataset.k === by) dir = -dir;
            else { by = b.dataset.k; dir = by === 'nm' ? 1 : -1; }
            apply();
          });
        });
      };
      apply();
    }).catch(err => console.error('career:', err));
  }
}

// Bound once, to the container rather than to what is in it: renderTeam runs
// again on every pick, and a listener added there would stack up a copy per
// team looked at -- and then open the dialog twice, which throws the second
// time. #team is in the page from the start, so this can sit outside.
// The season's row follows the dot instead of sitting under the chart, where on
// a phone it is behind the finger that asked for it. Above the dot by default,
// under it when there is no room, and clamped so an end-of-career dot does not
// push it off the side.
const crShow = e => {
  const hit = e.target.closest ? e.target.closest('.hit') : null;
  const tip = document.getElementById('crtip');
  const wrap = document.getElementById('crwrap');
  if (!tip || !wrap) return;
  if (!hit) { tip.hidden = true; return; }
  tip.textContent = hit.dataset.t;
  tip.hidden = false;
  const r = hit.getBoundingClientRect(), w = wrap.getBoundingClientRect();
  // Clamp to what is on screen, not to the drawing: the chart is wider than the
  // phone and scrolls, so the far end of it is off to the right and a tooltip
  // pinned inside the drawing would be too.
  const box = wrap.parentNode;
  const lo = box.scrollLeft + 2, hi = box.scrollLeft + box.clientWidth - tip.offsetWidth - 2;
  const left = Math.max(lo, Math.min(r.left + r.width / 2 - w.left - tip.offsetWidth / 2,
                                     Math.max(lo, hi)));
  const above = r.top - w.top - tip.offsetHeight - 4;
  tip.style.left = left + 'px';
  tip.style.top = (above < 2 ? r.bottom - w.top + 4 : above) + 'px';
};
document.getElementById('team').addEventListener('mouseover', crShow);
document.getElementById('team').addEventListener('touchstart', crShow, { passive: true });

document.getElementById('team').addEventListener('click', e => {
  if (e.target.closest && e.target.closest('.hit')) { crShow(e); return; }
  crShow({ target: document.body });
  const more = e.target.closest('.more');
  if (more) {
    openProgramme(more.dataset.date, more.dataset.code, more.dataset.mine);
    return;
  }
  const past = e.target.closest('.h2h');
  if (past && shown !== null) { openHistory(D.teams[shown], past.dataset.opp); return; }
  const link = e.target.closest('.tlink');
  if (link) {
    e.preventDefault();
    const i = Number(link.dataset.i);
    showTeam(i);
    setParam(D.teams[i], true);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }
});

const input = document.getElementById('team-input');
const sugg = document.getElementById('sugg');
const clearBtn = document.getElementById('clear');
const label = t => `${t.name} (${t.div})`;
// Fold case and diacritics: nobody types Pražačka with the háček when hunting.
const fold = s => String(s).toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
let keys = [];

// A datalist looked like the obvious control and is not: Chrome and Edge
// suppress it whenever the input carries autocomplete="off", and with 720
// entries the native list is a scroll rather than a search. This is a plain
// filtered listbox, so what it does is the same in every browser.
let matches = [], active = -1;

function closeList() {
  sugg.hidden = true; sugg.innerHTML = ''; matches = []; active = -1;
  input.setAttribute('aria-expanded', 'false');
}

function openList(q) {
  const f = fold(q);
  matches = f ? D.teams.map((t, i) => i).filter(i => keys[i].indexOf(f) >= 0) : [];
  if (!matches.length) {
    sugg.innerHTML = f ? '<p class="none">Žádný tým neodpovídá.</p>' : '';
    sugg.hidden = !f;
    input.setAttribute('aria-expanded', String(!!f));
    return;
  }
  const shown = matches.slice(0, 40);
  sugg.innerHTML = shown.map((i, n) => {
    const t = D.teams[i];
    return `<button type="button" role="option" data-i="${i}" aria-selected="${n === 0}">` +
           `${esc(t.name)}<span>${esc(t.div)}</span></button>`;
  }).join('') + (matches.length > shown.length
    ? `<p class="none">…a dalších ${matches.length - shown.length}</p>` : '');
  matches = shown;
  active = 0;
  sugg.hidden = false;
  input.setAttribute('aria-expanded', 'true');
}

function showClear() { clearBtn.hidden = !input.value; }

function choose(i) {
  input.value = label(D.teams[i]);
  renderTeam(i);
  setParam(D.teams[i], true);
  closeList();
  showClear();
  // The tap that picks a team is a mousedown we preventDefault, so focus never
  // leaves the input and the phone keyboard stays up over the fixtures the tap
  // just asked for. Nothing more is being typed, so let it go.
  input.blur();
}

clearBtn.addEventListener('click', () => {
  input.value = '';
  renderTeam(null);
  // Replaced, not pushed: clearing is undoing a choice, not making one, and
  // pushing it means Back lands on the empty page you just left rather than on
  // the team you were reading before it.
  setParam(null, false);
  closeList();
  showClear();
  input.focus();
});

function highlight(n) {
  const btns = sugg.querySelectorAll('button');
  if (!btns.length) return;
  active = (n + btns.length) % btns.length;
  btns.forEach((b, k) => b.setAttribute('aria-selected', String(k === active)));
  btns[active].scrollIntoView({ block: 'nearest' });
}

sugg.addEventListener('mousedown', e => {          // before blur
  const b = e.target.closest('button');
  if (b) { e.preventDefault(); choose(Number(b.dataset.i)); }
});
input.addEventListener('input', () => {
  showClear();
  if (!input.value.trim()) { renderTeam(null); setParam(null, false); closeList(); return; }
  openList(input.value);
});
input.addEventListener('keydown', e => {
  if (sugg.hidden) { if (e.key === 'ArrowDown') openList(input.value); return; }
  if (e.key === 'ArrowDown') { e.preventDefault(); highlight(active + 1); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); highlight(active - 1); }
  else if (e.key === 'Enter') {
    const btns = sugg.querySelectorAll('button');
    if (btns.length && active >= 0) { e.preventDefault(); choose(Number(btns[active].dataset.i)); }
  } else if (e.key === 'Escape') closeList();
});
input.addEventListener('focus', () => { if (input.value.trim()) openList(input.value); });
input.addEventListener('blur', () => setTimeout(closeList, 120));

// Links carry psmf.cz's own slug (?team=zde-je-misto). They carried the picker
// label, "Zde je místo ... (7-G)", until December 2026, and those links must keep
// opening, so the label and then the bare name are still accepted.
const lookup = v => {
  const s = D.teams.findIndex(t => t.sl === v);
  if (s >= 0) return s;
  const f = fold(v);
  const i = keys.indexOf(f);
  if (i >= 0) return i;
  // Fall back to the bare name, so a link shared last season still opens on the
  // team after it has moved division -- but only when the name picks out one.
  const stripped = f.replace(/\s*\([^)]*\)\s*$/, '');
  const bare = D.teams.map((t, n) => n).filter(n => fold(D.teams[n].name) === stripped);
  return bare.length === 1 ? bare[0] : null;
};

// The chosen team lives in the URL, so a link shares the view rather than the
// page, and picking one is a history entry so Back returns to the team you were
// looking at. Clearing replaces instead: it undoes a choice rather than making
// one, and as an entry of its own it made Back go to the empty page you had just
// left. Typing to filter does not touch the URL at all.
function setParam(t, push) {
  try {
    const u = new URL(location.href);
    if (t) u.searchParams.set('team', t.sl); else { u.searchParams.delete('team'); u.searchParams.delete('tab'); }
    if (u.href === location.href) return;
    if (push) history.pushState(null, '', u); else history.replaceState(null, '', u);
  } catch (e) { /* file:// and the like */ }
}

function showTeam(i) {
  input.value = i === null ? '' : label(D.teams[i]);
  renderTeam(i);
  closeList();
  showClear();
}

// Back and forward move between the teams you looked at.
window.addEventListener('popstate', () => {
  let i = null;
  try { i = lookup(new URLSearchParams(location.search).get('team') || ''); } catch (e) { }
  showTeam(i);
});

// Close the dialog on the X, on a click outside the panel, or on Escape (which
// <dialog> handles by itself). Team links inside it jump and close.
const dlg = document.getElementById('prog');
dlg.addEventListener('click', e => {
  const link = e.target.closest('.tlink');
  if (link) {
    e.preventDefault();
    const i = Number(link.dataset.i);
    dlg.close();
    showTeam(i);
    setParam(D.teams[i], true);
    window.scrollTo({ top: 0, behavior: 'smooth' });
    return;
  }
  if (e.target.closest('.x') || !e.target.closest('.progbox')) dlg.close();
});

// The script runs last; yielding two frames first lets the page paint before
// the fixtures are asked for.
function boot() {
  loadTeams();
}

// The fixtures are a megabyte and nobody needs them until a team is picked, so
// they arrive after the pitches are on screen. Until then the picker says so
// rather than sitting there looking broken.
function loadTeams() {
  const who = document.querySelector('.pick .who');
  input.disabled = true;
  input.placeholder = 'Načítám týmy…';
  fetch(TEAMS_URL)
    .then(r => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(data => {
      D.teams = data.teams || [];
      D.groups = data.groups || {};
      indexTeams();
      input.disabled = false;
      input.placeholder = 'Začněte psát název týmu…';
      if (who) who.textContent = `${D.teams.length} týmů · odkaz na vybraný tým lze sdílet`;
      let start = null;
      try { start = lookup(new URLSearchParams(location.search).get('team') || ''); } catch (e) { }
      if (start !== null) { input.value = label(D.teams[start]); renderTeam(start); setParam(D.teams[start], false); }
      showClear();
    })
    .catch(err => {
      input.placeholder = 'Rozpisy se nepodařilo načíst';
      if (who) who.textContent = 'Rozpisy se nenačetly — zkuste obnovit stránku.';
      console.error('teams.json:', err);
    });
}

if (window.requestAnimationFrame) {
  requestAnimationFrame(() => requestAnimationFrame(boot));
} else {
  boot();
}
"""

# The directory page: every measured ground, largest first. It was the foot of
# index.html, under the team, where it pushed the footer two screens down and
# was the same for every reader; it is its own page now, linked from a team's
# grounds and from where it used to be.
ALL_JS = VENUE_JS + THEME_JS + r"""
""" + RENDER_ALL + r"""
// Laying out forty-odd cards takes a moment and the script runs last, so
// without yielding first the browser never paints the spinner it replaces.
function boot() {
  renderAll();
  const load = document.getElementById('loading');
  if (load) load.hidden = true;
}
if (window.requestAnimationFrame) {
  requestAnimationFrame(() => requestAnimationFrame(boot));
} else {
  boot();
}
"""

hist_dir = f'"data/{HIST_DIR}"' if HIST_DIR else "null"
past_dir = f'"data/{PAST_DIR}"' if PAST_DIR else "null"
# Which season the page is about, so a career can say "letos" instead of
# naming it. Every competition rolls over together, so one is enough.
now_season = season_code(seen_seasons["hanspaulska-liga"][0])

# The page was a bare fragment -- no doctype, no head, no body. Browsers cope;
# the scrapers behind link previews do not, and WhatsApp was showing the title
# with the whole stylesheet run on after it. A real head, and Open Graph tags so
# nothing has to be guessed at.
SITE = "https://ondrejchmelar.github.io/psmf-pitches/"

# Cloudflare Web Analytics, the same site token as parainsights: both are served from
# ondrejchmelar.github.io, and Cloudflare keys a site on its hostname, so the visits land in
# one dashboard and are told apart by path. No cookies, nothing stored on the reader's
# device. Loaded only on the published host, so a page opened locally neither counts nor
# calls out.
ANALYTICS_TOKEN = "fb27179888c0414ca33f514014e088d2"
ANALYTICS = (
    "<script>if (location.hostname === 'ondrejchmelar.github.io') {"
    "const s = document.createElement('script'); s.defer = true;"
    "s.src = 'https://static.cloudflareinsights.com/beacon.min.js';"
    f"s.dataset.cfBeacon = '{{\"token\": \"{ANALYTICS_TOKEN}\"}}';"
    "document.head.appendChild(s); }</script>"
)
DESC = ("Vyberte tým a uvidíte celou sezonu: kdy a kde hraje, jak velké to hřiště je, "
        "v čem se na něm smí hrát, jestli se kryjí dresy a jak to dopadlo, když jste se "
        "se soupeřem potkali naposledy. Hanspaulská i všechny tři veteránské soutěže.")
TITLE = "Rozpis, hřiště a vzájemné zápasy — PSMF"
# A 1200x630 crop for the link preview: the photo files are 900 wide and the
# wrong shape, and every chat app that shows a large card wants that size.
def preview_card(code="MOTO1"):
    out = OUT / "og.jpg"
    src = ROOT / f"out/{code}_pitch1.png"
    if ARGS.no_images or not src.exists():
        return "og.jpg" if out.exists() else (V.get(code, {}).get("img") or "")
    import cv2
    img = cv2.imread(str(src))
    if img is None:
        return "og.jpg" if out.exists() else ""
    h, w = img.shape[:2]
    want = 1200 / 630
    # Take the widest band the picture allows, centred, then scale to size.
    bh = min(h, int(w / want))
    top = (h - bh) // 2
    crop = cv2.resize(img[top:top + bh], (1200, 630), interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(out), crop, [cv2.IMWRITE_JPEG_QUALITY, 82])
    return "og.jpg"


card = preview_card()

# Both pages carry the same footer: the credit and the privacy note belong
# wherever a name or a measurement is shown.
FOOTER = f"""<footer>
Podklad: ortofotomapa IPR Praha, 0,05&nbsp;m/px, EPSG:5514 (S-JTSK); snímkování vybráno
zvlášť pro každé hřiště. Rozpisy, výsledky, sestavy i komentáře rozhodčích jsou
z&nbsp;<a href="https://www.psmf.cz/">psmf.cz</a>, oficiálního webu Pražského svazu malého
fotbalu. Bez něj by tahle stránka nebyla a&nbsp;tam se dá všechno ověřit.
Vygenerováno {date.today().strftime("%-d. %-m. %Y")}.

<p class="priv"><b>Jména hráčů a osobní údaje.</b> Tuhle stránku dělá jeden hráč
Hanspaulské ligy ve volném čase a nekomerčně. Jména hráčů se tu ukazují jen
u&nbsp;{len(with_squad)} týmů ({", ".join(sorted(with_squad))}) a&nbsp;jen v&nbsp;rozsahu, v&nbsp;jakém je vede
<a href="https://www.psmf.cz/">psmf.cz</a>: odehrané zápasy, góly, chytané zápasy
a&nbsp;kolikrát vás rozhodčí označil za nejlepšího na hřišti. Nic víc se tu nedopočítává,
nic se odsud neposílá dál a&nbsp;stránka nemá reklamu. Návštěvy počítá
Cloudflare Web Analytics, bez cookies a&nbsp;bez ukládání čehokoli do vašeho prohlížeče.</p>

<p class="priv">Nechcete-li tu být uvedeni, stačí říct a&nbsp;při nejbližším sestavení
stránky zmizíte — <a href="https://github.com/ondrejchmelar/psmf-pitches/issues">napište
sem</a>. Zápas zůstane, protože to je záznam soutěže, ale vaše jméno u&nbsp;něj ne.
Platí to i&nbsp;pro celý tým. Když je něco špatně, napište taky — a&nbsp;nejspíš
i&nbsp;na <a href="https://www.psmf.cz/">psmf.cz</a>, protože chyba bývá už
v&nbsp;podkladech.</p>
</footer>"""

html = f"""<!doctype html>
<html lang="cs">
<head>
<meta charset="utf-8">
<title>{TITLE}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{DESC}">
<link rel="canonical" href="{SITE}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="PSMF — hřiště a rozpisy">
<meta property="og:locale" content="cs_CZ">
<meta property="og:title" content="{TITLE}">
<meta property="og:description" content="{DESC}">
<meta property="og:url" content="{SITE}">
<meta property="og:image" content="{SITE}{card}">
<meta property="og:image:alt" content="Ortofoto hřiště Motorlet se zakresleným obdélníkem">
<meta name="twitter:card" content="summary_large_image">
<style>{CSS}</style>
<script>{EARLY_JS}</script>
</head>
<body>

<div class="wrap">
<div class="top">
  <p class="eyebrow">PSMF &middot; Hanspaulsk&aacute;, veter&aacute;nsk&aacute;, super a ultra &middot; podzim 2026</p>
  <button type="button" class="theme" id="theme" aria-live="polite">motiv</button>
</div>
<h1>Celá sezona vašeho týmu na jedné stránce</h1>
<p class="lede">Vyberte tým a uvidíte jeho rozpis: kdy a kde se hraje, jak velké
to hřiště je a v čem se na něm smí hrát, jestli se kryjí dresy, co se tam hraje
před vámi a po vás — a jak to dopadlo, když jste se se soupeřem potkali
naposledy, i s tím, co k zápasu napsal rozhodčí. Hanspaulská a všechny tři
veteránské soutěže.</p>

<hr class="rule">
<div class="pick">
  <label for="team-input">Tým</label>
  <div class="combo">
    <input id="team-input" type="text" placeholder="Začněte psát název týmu&hellip;"
           role="combobox" aria-expanded="false" aria-autocomplete="list"
           aria-controls="sugg" spellcheck="false">
    <button type="button" class="clear" id="clear" hidden
            aria-label="Vymazat výběr týmu" title="Vymazat">&times;</button>
    <div class="sugg" id="sugg" role="listbox" hidden></div>
  </div>
  <span class="who">načítám rozpisy&hellip;</span>
</div>
<noscript><p class="lede" style="margin-top:18px">Výběr týmu probíhá v prohlížeči,
takže tahle část potřebuje JavaScript. Samotná měření jsou v souboru
<code>out/measurements.json</code> v repozitáři.</p></noscript>

<div id="team"></div>
<dialog id="prog" aria-label="Program na hřišti"></dialog>

<hr class="rule">
<p class="lede"><a href="hriste/">Všechna hřiště v adresáři</a> &middot;
{len(play)} hřišť od největšího, každé proměřené podle čar v ortofotomapě.</p>

{FOOTER}
</div>

<script type="application/json" id="psmf-data">{blob}</script>
<script>const TEAMS_URL = "data/{TEAMS_FILE}";
const HIST_DIR = {hist_dir};
const PAST_DIR = {past_dir};
const NOW_SEASON = "{now_season}";</script>
<script>{JS}</script>
{ANALYTICS}
</body>
</html>
"""

out = ROOT / "docs/index.html"
out.parent.mkdir(exist_ok=True)
(out.parent / ".nojekyll").touch()
out.write_text(html, "utf-8")
print(f"{out}  {out.stat().st_size/1e6:.2f} MB  "
      f"({len(play)} venues, {len(teams)} teams)")

ALL_TITLE = "Všechna hřiště v adresáři — PSMF"
ALL_DESC = (f"{len(play)} hřišť Pražského svazu malého fotbalu, každé proměřené podle čar "
            "v ortofotomapě IPR Praha: rozměr, plocha a v čem se na něm smí hrát.")
all_html = f"""<!doctype html>
<html lang="cs">
<head>
<meta charset="utf-8">
<!-- One folder down, so /hriste/ needs no .html; the photos and links resolve
     from the site root like index.html's do. -->
<base href="../">
<title>{ALL_TITLE}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{ALL_DESC}">
<link rel="canonical" href="{SITE}hriste/">
<meta property="og:type" content="website">
<meta property="og:site_name" content="PSMF — hřiště a rozpisy">
<meta property="og:locale" content="cs_CZ">
<meta property="og:title" content="{ALL_TITLE}">
<meta property="og:description" content="{ALL_DESC}">
<meta property="og:url" content="{SITE}hriste/">
<meta property="og:image" content="{SITE}{card}">
<meta property="og:image:alt" content="Ortofoto hřiště Motorlet se zakresleným obdélníkem">
<meta name="twitter:card" content="summary_large_image">
<style>{CSS}</style>
<script>{EARLY_JS}</script>
</head>
<body>

<div class="wrap">
<div class="top">
  <p class="eyebrow"><a href="./">PSMF &middot; rozpisy týmů</a> &middot; podzim 2026</p>
  <button type="button" class="theme" id="theme" aria-live="polite">motiv</button>
</div>
<h1>Všechna hřiště v adresáři</h1>
<p class="lede" style="margin-bottom:18px">{len(play)} hřišť, každé proměřené
podle čar v ortofotomapě IPR Praha s rozlišením 5&nbsp;cm na pixel. Nejmenší z nich,
{smallest["venue"]}, by se do největšího ({largest["venue"]})
vešlo {largest["area"] / smallest["area"]:.1f}&times;.</p>

<hr class="rule">
<h2>Od největšího</h2>
<div class="grid" id="all"></div>
<p class="loading" id="loading"><span class="sp" aria-hidden="true"></span>Načítám hřiště&hellip;</p>

{FOOTER}
</div>

<script type="application/json" id="psmf-data">{blob}</script>
<script>{ALL_JS}</script>
{ANALYTICS}
</body>
</html>
"""

(ROOT / "docs/hriste.html").unlink(missing_ok=True)
all_out = ROOT / "docs/hriste/index.html"
all_out.parent.mkdir(exist_ok=True)
all_out.write_text(all_html, "utf-8")
print(f"{all_out}  {all_out.stat().st_size/1e6:.2f} MB")
