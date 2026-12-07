// Cloudflare Pages Function: same-origin proxy for NSE cm-market live data.
// The browser cannot call mcp.nseindia.in directly (CORS allows NSE origins
// only), so this function does it server-side. No key, no state, no auth code.
// Cloudflare Access protects this route along with the static page.

const CM_URL = 'https://mcp.nseindia.in/cmmkt/mcp';

async function callTool(name, args = {}) {
  const response = await fetch(CM_URL, {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
      'accept': 'application/json, text/event-stream',
      'user-agent': 'fno-research/1.0',
    },
    body: JSON.stringify({
      jsonrpc: '2.0', id: 1, method: 'tools/call',
      params: { name, arguments: args },
    }),
  });
  if (!response.ok) throw new Error(`MCP HTTP ${response.status}`);
  let raw = await response.text();
  if ((response.headers.get('content-type') || '').includes('text/event-stream')) {
    const data = raw.split('\n').filter((l) => l.startsWith('data: ')).map((l) => l.slice(6).trim());
    raw = data[data.length - 1] || '';
  }
  const text = JSON.parse(raw)?.result?.content?.[0]?.text;
  if (!text) throw new Error('empty MCP payload');
  return JSON.parse(text);
}

function json(payload, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
  });
}

export async function onRequest({ request }) {
  if (request.method !== 'GET') return json({ state: 'unavailable', reason: 'method' }, 405);
  try {
    const [nifty, sectors, wrap] = await Promise.all([
      callTool('cm_get_index_quote', { indexName: 'NIFTY 50' }),
      callTool('cm_get_live_indices', { group: 'sectoral' }),
      callTool('cm_get_market_wrap', {}),
    ]);
    return json({
      state: 'ok',
      timestamp: nifty.nseTimestamp || null,
      generated_at: new Date().toISOString(),
      nifty: nifty.index || {},
      sector_indices: sectors.indices?.sectoral || [],
      breadth: wrap.equityIndices || {},
    });
  } catch (error) {
    // Never synthesize a live value: a failed feed is an explicit state.
    return json({ state: 'unavailable', reason: String(error?.message || error) }, 502);
  }
}
