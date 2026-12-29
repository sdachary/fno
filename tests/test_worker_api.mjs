import test from 'node:test';
import assert from 'node:assert/strict';
import worker from '../worker.js';
import { onRequest as api } from '../functions/api/[[path]].js';

function env(overrides = {}) {
  return {
    ASSETS: { fetch: async () => new Response('asset-ok', { status: 200 }) },
    SIGNALS_KV: { get: async () => null, put: async () => {}, delete: async () => {} },
    DATA_BUCKET: { get: async () => null, put: async () => {} },
    INGEST_SECRET: 'ingest-secret',
    TELEGRAM_WEBHOOK_SECRET: 'tg-secret',
    AUTHORIZED_USERS: '7757121908',
    GITHUB_REPO: 'sdachary/fno',
    ...overrides,
  };
}

test('worker routes /api/health and serves assets for non-api paths', async () => {
  const e = env();
  const health = await worker.fetch(new Request('https://fno.vayalabs.in/api/health'), e, {});
  assert.equal(health.status, 200);
  const body = await health.json();
  assert.equal(body.ok, true);
  assert.equal(body.service, 'fno-worker');

  const page = await worker.fetch(new Request('https://fno.vayalabs.in/'), e, {});
  assert.equal(await page.text(), 'asset-ok');
});

test('signals ingest requires X-Ingest-Key and stores published payload', async () => {
  const puts = [];
  const e = env({ SIGNALS_KV: { get: async () => null, put: async (...a) => puts.push(a), delete: async () => {} }, DATA_BUCKET: { get: async () => null, put: async (...a) => puts.push(['r2', ...a]) } });

  const bad = await api({ request: new Request('https://fno.vayalabs.in/api/signals?market=nse_equity', { method: 'POST', body: '{}' }), env: e });
  assert.equal(bad.status, 401);

  const payload = { days: [{ date: '2026-12-29', updates: [{ slot: '09:00', published: true, decision: 'no_trade' }] }] };
  const ok = await api({
    request: new Request('https://fno.vayalabs.in/api/signals?market=nse_equity', {
      method: 'POST', headers: { 'X-Ingest-Key': 'ingest-secret', 'content-type': 'application/json' }, body: JSON.stringify(payload),
    }),
    env: e,
  });
  assert.equal(ok.status, 200);
  assert.equal((await ok.json()).ok, true);
  assert.ok(puts.some((p) => p[0] === 'signals:nse_equity:latest'));
});

test('protected endpoints reject missing ingest key', async () => {
  const e = env();
  for (const [path, method] of [['/api/decide', 'POST'], ['/api/trigger', 'POST'], ['/api/analyze', 'POST']]) {
    const res = await api({ request: new Request(`https://fno.vayalabs.in${path}`, { method, body: '{}' }), env: e });
    assert.equal(res.status, 401, path);
  }
});

test('telegram webhook fails closed on bad secret and unknown user', async () => {
  const sent = [];
  const e = env({ TELEGRAM_BOT_TOKEN: 'bot', });
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts) => { sent.push({ url, body: JSON.parse(opts.body) }); return new Response('{}'); };
  try {
    const badSecret = await api({ request: new Request('https://fno.vayalabs.in/api/telegram', { method: 'POST', body: JSON.stringify({ message: { chat: { id: 1 }, from: { id: 7757121908 }, text: '/status' } }) }), env: e });
    assert.equal(badSecret.status, 401);

    const unknown = await api({ request: new Request('https://fno.vayalabs.in/api/telegram', { method: 'POST', headers: { 'X-Telegram-Bot-Api-Secret-Token': 'tg-secret' }, body: JSON.stringify({ message: { chat: { id: 2 }, from: { id: 999 }, text: '/status' } }) }), env: e });
    assert.equal(unknown.status, 200);
    assert.equal(sent.length, 0); // silent drop

    const ok = await api({ request: new Request('https://fno.vayalabs.in/api/telegram', { method: 'POST', headers: { 'X-Telegram-Bot-Api-Secret-Token': 'tg-secret' }, body: JSON.stringify({ message: { chat: { id: 7757121908 }, from: { id: 7757121908 }, text: '/help' } }) }), env: e });
    assert.equal(ok.status, 200);
    assert.equal(sent.length, 1);
    assert.match(sent[0].body.text, /paper signals/);
  } finally {
    globalThis.fetch = origFetch;
  }
});
