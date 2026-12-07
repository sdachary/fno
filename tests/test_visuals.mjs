import test from 'node:test';
import assert from 'node:assert/strict';
import { computeFlux, computeStructure, computeSuggestion, relativeStrength, trend, rsi, macd } from '../functions/lib/visuals.js';
import { FLUX, SUGGESTION, CHART } from '../functions/lib/config.js';

const bars = Array.from({ length: 60 }, (_, i) => ({
  date: `2026-10-${String((i % 28) + 1).padStart(2, '0')}`,
  open: 100 + i, high: 103 + i, low: 99 + i, close: 102 + i, volume: 1000,
}));

test('trend, RSI and MACD are computed from daily bars', () => {
  assert.ok(['up', 'down', 'sideways'].includes(trend(bars.map((b) => b.close))));
  const r = rsi(bars.map((b) => b.close));
  assert.ok(r > 0 && r <= 100);
  const m = macd(bars.map((b) => b.close));
  assert.ok(Number.isFinite(m.line) && Number.isFinite(m.signal));
});

test('flux uses live breadth and returns a bounded score', () => {
  const flux = computeFlux(bars, { breadth: { rose: 110, fell: 11 } }, FLUX, FLUX);
  assert.ok(flux.momentum_score >= -1 && flux.momentum_score <= 1);
  assert.ok(flux.flow_known);
});

test('structure and suggestion are explicit on bad data', () => {
  assert.equal(computeStructure([], CHART).state, 'unavailable');
  assert.equal(computeSuggestion({ state: 'ok' }, SUGGESTION).state, 'blocked');
  const suggestion = computeSuggestion({ state: 'ok', nifty: { last: 25921.2 },
    breadth: { rose: 110, fell: 11 }, timestamp: 'now' }, SUGGESTION);
  assert.equal(suggestion.state, 'paper_suggestion');
  assert.ok(suggestion.stop < suggestion.entry && suggestion.target > suggestion.entry);
});

test('relative strength ranks sector indices', () => {
  const result = relativeStrength([
    { indexName: 'NIFTY IT', percChange: 4.6 }, { indexName: 'NIFTY PHARMA', percChange: -0.5 },
  ], 0.87);
  assert.equal(result.leaders[0].name, 'NIFTY IT');
  assert.equal(result.laggards[0].name, 'NIFTY PHARMA');
});
