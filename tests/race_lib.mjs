// The "Výhled" ranges and the "Co když" grid against a brute-force oracle.
//
// The engine in build_page.py works on win/draw/loss only and treats goals not
// yet scored as ranges. The oracle below knows nothing of that: it plays out
// actual scorelines, builds the final table by SŘ čl. 10 as written, and
// records where every side finishes. For each win/draw/loss pattern the
// engine's [best, worst] must contain every place the oracle finds (sound),
// and should not be wider than they are (tight).
//
//   node --test tests/
//
// SŘ čl. 10, as on psmf.cz/dokumenty/soutezni-rad-5-1/:
//   two level:   points in their meetings, goal difference in them, goals in them
//   three+:      a mini-table of their meetings -- points; with four or more,
//                then the meeting of the sides still level; then the
//                mini-table's goal difference, then its goals
//   then:        goal difference over the season, then goals scored
//   then:        a play-off match or the lot -- we call that undecided.
// Points 2/1/0 (čl. 42); a forfeit is 6:0 (čl. 43) and arrives as a score.

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// --- the engine, lifted out of build_page.py as it ships ---------------------
const SRC = readFileSync(new URL('../build_page.py', import.meta.url), 'utf8');
const fn = name => {
  const i = SRC.indexOf(`\nfunction ${name}(`);
  assert.ok(i >= 0, `${name} not found in build_page.py`);
  const j = SRC.indexOf('\n}\n', i);
  return SRC.slice(i, j + 3);
};
const engine = new Function(['tieCmp', 'tieBase', 'groupRace', 'whatIfScen'].map(fn).join('\n')
  + '\nreturn {tieCmp, tieBase, groupRace, whatIfScen};')();

// --- the oracle ---------------------------------------------------------------
// Returns, per team, [lo, hi]: its place, or the span of places when the rules
// run out before separating it from someone (play-off/lot).
function finalPlaces(names, base, matches) {
  const N = names.length, at = new Map(names.map((n, i) => [n, i]));
  const pts = base.pts.slice(), gf = base.gf.slice(), ga = base.ga.slice();
  const meet = Array.from({length: N}, () => Array.from({length: N}, () => ({p: 0, f: 0, a: 0})));
  for (const m of matches) {
    const h = at.get(m.home), a = at.get(m.away);
    const ph = m.hg > m.ag ? 2 : m.hg === m.ag ? 1 : 0, pa = 2 - ph;
    meet[h][a].p += ph; meet[h][a].f += m.hg; meet[h][a].a += m.ag;
    meet[a][h].p += pa; meet[a][h].f += m.ag; meet[a][h].a += m.hg;
    if (m.scenario) { pts[h] += ph; pts[a] += pa; gf[h] += m.hg; ga[h] += m.ag; gf[a] += m.ag; ga[a] += m.hg; }
  }
  // Sort one set of sides level on points into blocks; a block of more than
  // one is a tie the rules cannot break.
  const order = group => {
    if (group.length === 1) return [group];
    const mini = i => group.reduce((s, j) => j === i ? s : {p: s.p + meet[i][j].p, f: s.f + meet[i][j].f, a: s.a + meet[i][j].a}, {p: 0, f: 0, a: 0});
    const keys = [
      i => mini(i).p,
      ...(group.length >= 4 ? ['direct'] : []),
      i => mini(i).f - mini(i).a,
      i => mini(i).f,
      i => gf[i] - ga[i],
      i => gf[i],
    ];
    const split = (set, ki) => {
      if (set.length === 1 || ki >= keys.length) return [set];
      const k = keys[ki];
      if (k === 'direct') {
        // only a pair can be split by "their" meeting; three or more still level
        // inside a mini-table of four is a case the rule does not spell out
        if (set.length === 2) {
          const [p, q] = set;
          if (meet[p][q].p !== meet[q][p].p) return meet[p][q].p > meet[q][p].p ? [[p], [q]] : [[q], [p]];
        } else if (set.length > 2) throw new Error('ambiguous');
        return split(set, ki + 1);
      }
      const by = new Map();
      for (const i of set) { const v = k(i); if (!by.has(v)) by.set(v, []); by.get(v).push(i); }
      return [...by.keys()].sort((u, v) => v - u).flatMap(v => split(by.get(v), ki + 1));
    };
    return split(group, 0);
  };
  const byPts = new Map();
  for (let i = 0; i < N; i++) { if (!byPts.has(pts[i])) byPts.set(pts[i], []); byPts.get(pts[i]).push(i); }
  const out = Array(N);
  let place = 1;
  for (const p of [...byPts.keys()].sort((u, v) => v - u)) for (const block of order(byPts.get(p))) {
    for (const i of block) out[i] = [place, place + block.length - 1];
    place += block.length;
  }
  return out;
}

// Scorelines to try for each result: small and large margins, few and many
// goals, so goal difference and goals scored both get pulled both ways.
const SCORES = {0: [[1, 0], [9, 0], [9, 8], [40, 0]], 1: [[0, 0], [6, 6], [40, 40]], 2: [[0, 1], [0, 9], [8, 9], [0, 40]]};

// For every win/draw/loss pattern, the union of oracle places per team.
function oracleRanges(rows, played, left) {
  const names = rows.map(r => r[0]), N = names.length;
  const base = {pts: rows.map(r => r[7]), gf: rows.map(r => r[5]), ga: rows.map(r => r[6])};
  const total = 3 ** left.length;
  const lo = Array.from({length: total}, () => Array(N).fill(99));
  const hi = Array.from({length: total}, () => Array(N).fill(0));
  let skipped = 0;
  for (let k = 0; k < total; k++) {
    const os = left.map((_, j) => Math.floor(k / 3 ** j) % 3);
    const choice = os.map(o => SCORES[o]);
    const walk = (j, acc) => {
      if (j === left.length) {
        let f;
        try { f = finalPlaces(names, base, played.concat(acc)); } catch (e) { skipped++; return; }
        for (let i = 0; i < N; i++) { lo[k][i] = Math.min(lo[k][i], f[i][0]); hi[k][i] = Math.max(hi[k][i], f[i][1]); }
        return;
      }
      for (const [hg, ag] of choice[j]) walk(j + 1, acc.concat({...left[j], hg, ag, scenario: true}));
    };
    walk(0, []);
  }
  return {lo, hi, total, skipped};
}

// The engine's per-pattern ranges for one team, through whatIfScen as the grid uses it.
function engineRanges(rows, played, left, me) {
  const l = left.slice(); l.played = played;
  return engine.whatIfScen(rows, l, me);
}

function check(rows, played, left, label, {tight = true} = {}) {
  const O = oracleRanges(rows, played, left);
  let loose = 0;
  for (let x = 0; x < rows.length; x++) {
    const E = engineRanges(rows, played, left, rows[x][0]);
    for (let k = 0; k < O.total; k++) {
      if (O.lo[k][x] === 99) continue;  // every realisation was ambiguous by the rules
      const msg = `${label}: ${rows[x][0]}, pattern ${k}: engine ${E.lo[k]}–${E.hi[k]}, oracle ${O.lo[k][x]}–${O.hi[k][x]}`;
      assert.ok(E.lo[k] <= O.lo[k][x] && E.hi[k] >= O.hi[k][x], 'unsound ' + msg);
      if (E.lo[k] !== O.lo[k][x] || E.hi[k] !== O.hi[k][x]) { loose++; if (tight) assert.fail('loose ' + msg); }
    }
  }
  // groupRace (the table's Výhled) must be the union of the same patterns
  const l = left.slice(); l.played = played;
  const R = engine.groupRace(rows, l);
  for (let x = 0; x < rows.length; x++) {
    let a = 99, b = 0;
    for (let k = 0; k < O.total; k++) if (O.lo[k][x] !== 99) { a = Math.min(a, O.lo[k][x]); b = Math.max(b, O.hi[k][x]); }
    if (a === 99) continue;
    assert.ok(R.best[x] <= a && R.worst[x] >= b, `${label}: Výhled ${rows[x][0]} ${R.best[x]}–${R.worst[x]} misses ${a}–${b}`);
    if (tight) assert.equal(`${R.best[x]}–${R.worst[x]}`, `${a}–${b}`, `${label}: Výhled ${rows[x][0]} wider than the rules allow`);
  }
  return {loose, skipped: O.skipped};
}


export { engine, finalPlaces, oracleRanges, engineRanges, check, SCORES };

// --- random groups ----------------------------------------------------------------
// Small groups with low scores, so ties on points -- and on everything after
// points -- come up far more often than they do in a real season.
function rng(seed) { return () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; }; }
function randomGroup(seed, teams, roundsLeft) {
  const r = rng(seed), names = Array.from({length: teams}, (_, i) => 'T' + i);
  const pairs = [];
  for (let i = 0; i < teams; i++) for (let j = i + 1; j < teams; j++) pairs.push(r() < 0.5 ? [names[i], names[j]] : [names[j], names[i]]);
  // shuffle and hold the last few back as "left"
  for (let i = pairs.length - 1; i > 0; i--) { const j = Math.floor(r() * (i + 1)); [pairs[i], pairs[j]] = [pairs[j], pairs[i]]; }
  const nLeft = Math.min(pairs.length, roundsLeft * Math.floor(teams / 2));
  const left = pairs.slice(0, nLeft).map(([home, away]) => ({home, away}));
  const played = pairs.slice(nLeft).map(([home, away]) => ({home, away, hg: Math.floor(r() * 3), ag: Math.floor(r() * 3)}));
  const rows = names.map(n => {
    let p = 0, f = 0, a = 0, z = 0, v = 0, d = 0, l = 0;
    for (const m of played) {
      if (m.home !== n && m.away !== n) continue;
      const my = m.home === n ? m.hg : m.ag, th = m.home === n ? m.ag : m.hg;
      z++; f += my; a += th;
      if (my > th) { v++; p += 2; } else if (my === th) { d++; p++; } else l++;
    }
    if (r() < 0.1) p -= 1 + Math.floor(r() * 2);  // a point deduction now and then
    return [n, z, v, d, l, f, a, p];
  });
  rows.sort((x, y) => y[7] - x[7]);
  return {rows, played, left};
}

export { randomGroup };
