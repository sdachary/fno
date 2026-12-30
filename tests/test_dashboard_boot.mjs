// Runs the whole dashboard script against a stub DOM. String-marker tests once
// stayed green while the committed script could not even be parsed.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const html = readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');
const source = html.match(/<script>([\s\S]*)<\/script>/)[1];

function node() {
  const n = {
    textContent: '', className: '', hidden: false, title: '', style: {}, dataset: {},
    childElementCount: 0, children: [],
    classList: { add() {}, remove() {}, toggle() {} },
    setAttribute() {}, removeAttribute() {}, addEventListener() {},
    append(...c) { n.children.push(...c); },
    appendChild(c) { n.children.push(c); n.childElementCount += 1; },
    replaceChildren(...c) { n.children = c; n.childElementCount = c.length; },
  };
  return n;
}

async function boot({ market = 'nse_equity', respond }) {
  const nodes = new Map(), timers = [], errors = [];
  const byId = (id) => { if (!nodes.has(id)) nodes.set(id, node()); return nodes.get(id); };
  const context = {
    URL, URLSearchParams, AbortSignal, console,
    location: new URL(`https://example.test/?market=${market}`),
    history: { replaceState() {} },
    localStorage: { getItem: () => null, setItem() {} },
    document: {
      documentElement: node(), getElementById: byId,
      createElement: node, querySelectorAll: () => [],
    },
    getComputedStyle: () => ({ getPropertyValue: () => '' }),
    matchMedia: () => ({ addEventListener() {} }),
    requestAnimationFrame: (fn) => fn(),
    setTimeout: (fn, ms) => { timers.push(ms); return 0; },
    fetch: async (url) => {
      const body = respond(String(url));
      return { ok: body !== undefined, status: body === undefined ? 404 : 200, json: async () => body };
    },
  };
  context.window = context;
  process.on('unhandledRejection', (e) => errors.push(e));
  vm.runInNewContext(source, context);
  for (let i = 0; i < 20; i += 1) await new Promise((r) => setImmediate(r));
  return { byId, timers, errors };
}

const live = { state: 'ok', nifty: { last: 25000, percChange: 0.5 }, generated_at: '2026-12-30T05:00:00Z' };
const snapshot = (market, slot, entry) => ({
  market, currency: 'USD', generated_at: new Date().toISOString(),
  days: [{ date: '2026-12-30', updates: [{ slot, published: true, decision: 'bullish',
    label: 'signal', contract: { entry, stop: 1, target: 9, lots: 1, max_loss_inr: 500 } }] }],
});

test('the dashboard boots, renders, and polls on a real delay', async () => {
  const { byId, timers, errors } = await boot({
    market: 'us_options',
    respond: (url) => (url.startsWith('/api/live') ? live : snapshot('us_options', '21:00', 5)),
  });
  assert.deepEqual(errors, []);
  assert.match(byId('nifty').textContent, /NIFTY 25000\.00/);
  assert.equal(byId('c-entry').textContent, '$5.00');
  assert.equal(byId('slots').children.length, 1);
  assert.ok(timers.includes(20000) && timers.includes(60000), `timers: ${timers}`);
});

test("another market's snapshot is never shown under the selected tab", async () => {
  const { byId } = await boot({
    market: 'us_equity',
    respond: (url) => {
      if (url.startsWith('/api/live')) return live;
      return url.startsWith('/signals.json') ? snapshot('nse_equity', '09:00', 5) : undefined;
    },
  });
  assert.equal(byId('decision-h').textContent, 'NO SIGNAL YET');
});
