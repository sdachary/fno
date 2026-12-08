import test from 'node:test';
import assert from 'node:assert/strict';
import { onRequest } from '../functions/api/live.js';

function mcp(value) {
  return new Response(JSON.stringify({
    result: { content: [{ type: 'text', text: JSON.stringify(value) }] },
  }), { headers: { 'content-type': 'application/json' } });
}

test('live proxy merges the three NSE tools', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (_url, options) => {
    const name = JSON.parse(options.body).params.name;
    if (name === 'cm_get_index_quote') {
      return mcp({ nseTimestamp: '07-Dec-2026 15:40:00', index: { last: 25921.2, percChange: 0.87 } });
    }
    if (name === 'cm_get_live_indices') {
      return mcp({ indices: { sectoral: [{ indexName: 'NIFTY IT', percChange: 4.6 }] } });
    }
    if (name === 'get_index_history') {
      const bars = Array.from({ length: 60 }, (_, i) => ({
        date: `2026-10-${String((i % 28) + 1).padStart(2, '0')}`,
        open: 100 + i, high: 103 + i, low: 99 + i, close: 102 + i, volume: 1000,
      }));
      return mcp({ data: bars });
    }
    return mcp({ equityIndices: { rose: 110, fell: 11 } });
  };
  try {
    const response = await onRequest({ request: new Request('https://fno-signals.pages.dev/api/live') });
    assert.equal(response.status, 200);
    const payload = await response.json();
    assert.equal(payload.state, 'ok');
    assert.equal(payload.nifty.last, 25921.2);
    assert.equal(payload.sector_indices[0].indexName, 'NIFTY IT');
    assert.equal(payload.breadth.rose, 110);
    assert.equal(payload.sparkline.length, 30);
    assert.equal(payload.suggestion.state, 'paper_suggestion');
    assert.ok(payload.flux.momentum_score !== undefined);
    assert.equal(response.headers.get('cache-control'), 'no-store');
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('live proxy fails closed on an MCP error', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response('down', { status: 503 });
  try {
    const response = await onRequest({ request: new Request('https://fno-signals.pages.dev/api/live') });
    assert.equal(response.status, 502);
    assert.equal((await response.json()).state, 'unavailable');
  } finally {
    globalThis.fetch = originalFetch;
  }
});
