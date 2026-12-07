// Mirrored from config/conditions.toml, config/trading.toml and config/research.toml.
// These are presentation/method values, not new trading parameters. Keep in
// sync with the TOML files; tests/test_config_mirror.py checks the numbers.
export const FLUX = {
  macdWeight: 0.2,
  rsiWeight: 0.2,
  breadthWeight: 0.2,
  volumeWeight: 0.3,
  strongBullish: 0.7,
  bullish: 0.3,
  bearish: -0.3,
  strongBearish: -0.7,
};

export const SUGGESTION = {
  stopPct: 0.03,
  targetInr: 200.0,
  lotFallback: 75,
};

export const CHART = { lookback: 3, window: 40, zoneLife: 12 };
