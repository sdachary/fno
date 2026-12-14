import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const html = readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');

function extractFunction(name) {
  const start = html.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `web/index.html must define ${name}`);
  const open = html.indexOf('{', start);
  let depth = 0;
  for (let index = open; index < html.length; index += 1) {
    if (html[index] === '{') depth += 1;
    if (html[index] === '}') depth -= 1;
    if (depth === 0) return html.slice(start, index + 1);
  }
  throw new Error(`unterminated function ${name}`);
}

function loadFormatters() {
  const names = ['finite', 'num', 'signed', 'signedPct', 'money', 'rupees', 'snapshotAgeHours'];
  const sources = names.map(extractFunction);
  return new Function(`${sources.join('\n')}\nreturn {${names.join(',')}};`)();
}

test('missing numbers stay unavailable while real zero remains zero', () => {
  const { finite, num, signed, rupees } = loadFormatters();
  assert.equal(finite(null), null);
  assert.equal(finite(undefined), null);
  assert.equal(finite(''), null);
  assert.equal(finite('   '), null);
  assert.equal(finite(false), null);
  assert.equal(finite(Number.NaN), null);
  assert.equal(finite(0), 0);
  assert.equal(finite('0'), 0);
  assert.equal(finite('12.5'), 12.5);
  assert.equal(num(null), '—');
  assert.equal(num(0), '0.00');
  assert.equal(signed(null), '—');
  assert.equal(rupees(null), '—');
  assert.equal(rupees(0), '₹0');
});

test('a stale snapshot is detected without guessing a live decision', () => {
  const { snapshotAgeHours } = loadFormatters();
  const now = Date.parse('2026-12-14T12:00:00Z');
  assert.equal(snapshotAgeHours('2026-12-07T06:30:00Z', now), 173.5);
  assert.ok(snapshotAgeHours('2026-12-14T11:00:00Z', now) < 24);
  assert.equal(snapshotAgeHours(null, now), null);
});

test('the decision terminal uses bounded, non-overlapping refreshes', () => {
  assert.match(html, /AbortSignal\.timeout\(10000\)/);
  assert.match(html, /Promise\.allSettled/);
  assert.doesNotMatch(html, /setInterval\(/);
});

test('the decision terminal keeps two slots and accessible chart controls', () => {
  assert.match(html, /SLOT_TIMES=\['09:00','12:00'\]/);
  assert.match(html, /Not published yet/);
  assert.match(html, /addEventListener\('pointermove'/);
  assert.match(html, /addEventListener\('keydown'/);
  assert.doesNotMatch(html, /\.innerHTML/);
});

test('the equity paper lab keeps missing feeds unavailable', () => {
  assert.match(html, /function renderEquity\(state,evidence\)/);
  assert.match(html, /Feed unavailable/);
  assert.match(html, /missing_fields/);
  assert.match(html, /availableValues\.hidden=false/);
  assert.match(html, /notional_target_met/);
  assert.match(html, /function diagnostic/);
  assert.match(html, /function renderAction/);
  assert.match(html, /function applyTheme/);
  assert.match(html, /class="price-map"/);
  assert.doesNotMatch(html, /\.innerHTML/);
});
