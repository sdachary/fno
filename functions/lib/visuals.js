// Pure visual computations for the static Pages frontend. No network, no state,
// no order path. Idea donor for structure: market-lab (MIT, see third_party/).

function sma(values, period) {
  if (values.length < period) return null;
  const slice = values.slice(-period);
  return slice.reduce((a, b) => a + b, 0) / period;
}

function emaSeries(values, period) {
  const k = 2 / (period + 1);
  let previous = values[0];
  const out = [previous];
  for (const value of values.slice(1)) {
    previous = value * k + previous * (1 - k);
    out.push(previous);
  }
  return out;
}

export function trend(closes) {
  const fast = sma(closes, 20);
  const slow = sma(closes, 50);
  const last = closes[closes.length - 1];
  if (fast == null || slow == null) return 'sideways';
  if (last > fast && fast > slow) return 'up';
  if (last < fast && fast < slow) return 'down';
  return 'sideways';
}

export function rsi(closes, period = 14) {
  if (closes.length <= period) return null;
  let gains = 0, losses = 0;
  for (let i = 1; i <= period; i++) {
    const change = closes[i] - closes[i - 1];
    if (change > 0) gains += change; else losses -= change;
  }
  let avgGain = gains / period, avgLoss = losses / period;
  for (let i = period + 1; i < closes.length; i++) {
    const change = closes[i] - closes[i - 1];
    avgGain = (avgGain * (period - 1) + Math.max(change, 0)) / period;
    avgLoss = (avgLoss * (period - 1) + Math.max(-change, 0)) / period;
  }
  if (avgLoss === 0) return 100;
  return 100 - 100 / (1 + avgGain / avgLoss);
}

export function macd(closes) {
  if (closes.length < 35) return null;
  const fast = emaSeries(closes, 12);
  const slow = emaSeries(closes, 26);
  const offset = fast.length - slow.length;
  const line = fast.slice(offset).map((v, i) => v - slow[i]);
  const signal = emaSeries(line, 9);
  return { line: line[line.length - 1], signal: signal[signal.length - 1] };
}

export function computeFlux(daily, live, weights, thresholds) {
  const closes = daily.map((b) => b.close);
  const volumes = daily.map((b) => b.volume || 0);
  const m = macd(closes);
  const r = rsi(closes);
  const trendTerm = trend(closes) === 'up' ? 1 : trend(closes) === 'down' ? -1 : 0;
  const rsiTerm = r == null ? 0 : (r - 50) / 50;
  const macdTerm = m == null ? 0 : m.line > m.signal ? 1 : -1;
  const breadth = live.breadth || {};
  const rose = Number(breadth.rose || 0), fell = Number(breadth.fell || 0);
  const breadthValue = rose + fell > 0 ? rose / (rose + fell) : null;
  const breadthTerm = breadthValue == null ? 0 : 2 * breadthValue - 1;
  const recent = volumes.slice(-20);
  const prior = volumes.slice(-40, -20);
  const avgRecent = recent.reduce((a, b) => a + b, 0) / (recent.length || 1);
  const avgPrior = prior.reduce((a, b) => a + b, 0) / (prior.length || 1);
  const volumeTerm = avgPrior > 0 ? avgRecent / avgPrior - 1 : 0;
  const total = 1 + weights.macdWeight + weights.rsiWeight + weights.breadthWeight + weights.volumeWeight;
  const raw = (trendTerm + weights.macdWeight * macdTerm + weights.rsiWeight * rsiTerm
    + weights.breadthWeight * breadthTerm + weights.volumeWeight * volumeTerm) / total;
  const score = Math.tanh(raw);
  let direction = 'neutral';
  if (score >= thresholds.strongBullish) direction = 'strong_bullish';
  else if (score >= thresholds.bullish) direction = 'bullish';
  else if (score <= thresholds.strongBearish) direction = 'strong_bearish';
  else if (score <= thresholds.bearish) direction = 'bearish';
  return {
    trend: trend(closes), momentum_score: Number(score.toFixed(4)),
    direction, breadth: breadthValue, volume_ratio: avgPrior > 0 ? Number((avgRecent / avgPrior).toFixed(3)) : null,
    flow_known: breadthValue != null,
  };
}

export function computeStructure(bars, cfg) {
  const usable = bars.filter((b) => [b.open, b.high, b.low, b.close]
    .every((v) => Number.isFinite(Number(v))))
    .map((b) => ({ date: b.date, open: +b.open, high: +b.high, low: +b.low, close: +b.close }));
  if (usable.length < 2 * cfg.lookback + 2) {
    return { state: 'unavailable', candles: [], levels: [], zones: [] };
  }
  const swings = [];
  for (let i = cfg.lookback; i < usable.length - cfg.lookback; i++) {
    const window = usable.slice(i - cfg.lookback, i + cfg.lookback + 1);
    if (usable[i].high === Math.max(...window.map((b) => b.high))) swings.push({ index: i, kind: 'high', price: usable[i].high });
    if (usable[i].low === Math.min(...window.map((b) => b.low))) swings.push({ index: i, kind: 'low', price: usable[i].low });
  }
  const zones = [];
  for (const swing of swings) {
    for (let j = swing.index + 1; j < Math.min(swing.index + cfg.zoneLife, usable.length); j++) {
      const broke = swing.kind === 'high' ? usable[j].close > swing.price : usable[j].close < swing.price;
      if (!broke) continue;
      const candidates = usable.slice(Math.max(0, swing.index - 5), swing.index + 1)
        .filter((b) => swing.kind === 'high' ? b.close < b.open : b.close > b.open);
      if (candidates.length) {
        const zone = candidates[candidates.length - 1];
        zones.push({ kind: swing.kind === 'high' ? 'bullish' : 'bearish', low: zone.low, high: zone.high });
      }
      break;
    }
  }
  const last = usable[usable.length - 1].close;
  const live = zones.filter((z) => !(z.kind === 'bullish' && last < z.low) && !(z.kind === 'bearish' && last > z.high));
  return {
    state: 'ok', candles: usable.slice(-cfg.window),
    levels: swings.slice(-6).map((s) => ({ kind: s.kind, price: s.price })),
    zones: live.slice(-4),
  };
}

export function computeSuggestion(live, cfg) {
  const entry = Number(live?.nifty?.last);
  if (!Number.isFinite(entry) || entry <= 0) return { state: 'blocked', reason: 'no_index_price' };
  const stop = entry * (1 - cfg.stopPct);
  const target = entry + cfg.targetInr / cfg.lotFallback;
  const breadth = live.breadth || {};
  const decision = Number(breadth.rose || 0) > Number(breadth.fell || 0) ? 'bullish'
    : Number(breadth.fell || 0) > Number(breadth.rose || 0) ? 'bearish' : 'neutral';
  return {
    state: 'paper_suggestion', basis: 'live NSE cash index; points, not premium; no order path',
    timestamp: live.timestamp || null, decision,
    entry: +entry.toFixed(2), stop: +stop.toFixed(2), target: +target.toFixed(2),
    risk_points: +(entry - stop).toFixed(2), reward_points: +(target - entry).toFixed(2),
    reward_to_risk: +((target - entry) / (entry - stop)).toFixed(2),
  };
}

export function relativeStrength(indices, benchmarkChange) {
  const rows = (indices || [])
    .filter((i) => Number.isFinite(Number(i.percChange)))
    .map((i) => ({ name: i.indexName, change_pct: +i.percChange,
                   vs_benchmark_pct: +(i.percChange - benchmarkChange).toFixed(4) }))
    .sort((a, b) => b.vs_benchmark_pct - a.vs_benchmark_pct);
  if (!rows.length) return { state: 'unavailable', rows: [] };
  return { state: 'ok', rows, leaders: rows.slice(0, 5), laggards: rows.slice(-5).reverse() };
}
