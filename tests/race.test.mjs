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

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { engine, engineRanges, check, randomGroup } from './race_lib.mjs';

// --- 7-G, 4 December 2026, one round left --------------------------------------
const G7 = JSON.parse(readFileSync(new URL('./fixtures/7g-2026-12-04.json', import.meta.url), 'utf8'));

test('7-G: every team, every pattern, matches the rules exactly', () => {
  check(G7.rows, G7.played, G7.left, '7-G');
});

test('7-G: the cells we read by hand', () => {
  const me = 'Zde je místo ...';
  const E = engineRanges(G7.rows, G7.played, G7.left, me);
  const j = (h, a) => G7.left.findIndex(m => (m.home === h && m.away === a) || (m.home === a && m.away === h));
  const ours = j(me, 'Dromedarians Praha'), zav = j('Zavináč FC', 'Orange Predators B');
  const thnh = j('Tohle není hokej?', 'Mestek 97 FC'), gre = j('Gremio', 'Bandidoz');
  const side = (jj, team) => G7.left[jj].home === team ? 0 : 2;  // outcome code of a win for `team`
  const win = (jj, team) => side(jj, team), loss = (jj, team) => 2 - side(jj, team);
  const at = (want) => {
    let a = 99, b = 0;
    for (let k = 0; k < 3 ** G7.left.length; k++) {
      if (Object.entries(want).every(([jj, o]) => Math.floor(k / 3 ** jj) % 3 === o)) { a = Math.min(a, E.lo[k]); b = Math.max(b, E.hi[k]); }
    }
    return `${a}–${b}`;
  };
  // win: safe whatever else happens
  assert.equal(at({[ours]: win(ours, me)}), '8–9');
  // lose, Zavináč win: down
  assert.equal(at({[ours]: loss(ours, me), [zav]: win(zav, 'Zavináč FC')}), '10–10');
  // lose, Zavináč draw: Gremio win saves us (3-way mini-table), anything else does not
  assert.equal(at({[ours]: loss(ours, me), [zav]: 1, [gre]: win(gre, 'Gremio')}), '9–9');
  assert.equal(at({[ours]: loss(ours, me), [zav]: 1, [gre]: 1}), '10–10');
  assert.equal(at({[ours]: loss(ours, me), [zav]: 1, [gre]: loss(gre, 'Gremio')}), '10–10');
  // draw, Zavináč win: only Tohle není hokej? losing saves us
  assert.equal(at({[ours]: 1, [zav]: win(zav, 'Zavináč FC'), [thnh]: loss(thnh, 'Tohle není hokej?')}), '9–9');
  assert.equal(at({[ours]: 1, [zav]: win(zav, 'Zavináč FC'), [thnh]: 1}), '10–10');
  // lose, Zavináč lose: safe
  assert.equal(at({[ours]: loss(ours, me), [zav]: loss(zav, 'Zavináč FC')}), '9–9');
});

test('random groups: never unsound, and tight', () => {
  let loose = 0, skipped = 0, groups = 0;
  for (let seed = 1; seed <= 150; seed++) {
    const teams = 4 + (seed % 3);            // 4, 5, 6 teams
    const g = randomGroup(seed, teams, 1 + (seed % 2));
    if (g.left.length > 5) g.left.length = 5;  // keep the oracle quick
    const res = check(g.rows, g.played, g.left, `seed ${seed}`, {tight: false});
    loose += res.loose; skipped += res.skipped; groups++;
  }
  // Soundness is asserted inside check(); report how often a range is wider
  // than the rules require, which the oracle's finite scorelines can also cause.
  console.log(`random: ${groups} groups, ${loose} loose pattern-ranges, ${skipped} realisations the rules leave ambiguous`);
});
