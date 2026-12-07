"""Market Status Page — Flux Animation + signals.json Consumer.

Single self-contained HTML file with:
1. Flux animation canvas (money flow particles + momentum vectors)
2. Two updates/day side by side (09:00 plan, 12:00 check)
3. Contract card when trade signaled
4. Ledger + model comparison
5. Runtime capital/loss cap configuration

No external scripts, no build step. Opens from disk or Cloudflare Pages.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .books import divergence_summary, evaluate_discipline

# Notes
ADDED_NOTE = (
    "Trades taken with no system signal. Each one is either a missed "
    "opportunity or uncontrolled risk, never a validated result."
)
REPORT_ONLY = "Report only. Never a validated result."
NO_TRADE_NOTE = (
    "No contract cleared the filters. Declining to trade is the correct output "
    "when nothing fits the risk limit and the liquidity floor, so this is a "
    "result rather than a failure to find something."
)
MODEL_NOTE = (
    "A model earns its place by beating the rules-only baseline after charges. "
    "No model has been evaluated yet, so there is no comparison to show."
)
MODEL_PENDING = "Not yet evaluated — no model has run."
MODEL_NO_EDGE = "Evaluated — no model beat the rules-only baseline after charges."
MODEL_EDGE = "Evaluated — at least one model beat the rules-only baseline after charges."
MODEL_NO_BASELINE = "No rules-only baseline supplied, so there is nothing to compare against."
BASELINE_ROLE = "baseline"


def divergence_panel(trades: list[dict[str, Any]], max_added_rate_pct: float) -> dict[str, Any]:
    summary = divergence_summary(trades)
    ok, reasons = evaluate_discipline(summary, max_added_rate_pct)
    return {
        **summary,
        "added_count": summary["counts"]["added"],
        "added_limit_pct": max_added_rate_pct,
        "discipline_ok": ok,
        "discipline_reasons": reasons,
        "added_note": ADDED_NOTE,
        "report_only": REPORT_ONLY,
    }


def contract_card(outcome: dict[str, Any] | Exception) -> dict[str, Any]:
    """Build contract card from signal dict or exception.

    Accepts either:
    - An Exception (returns error state)
    - A signal dict with "contract" key containing the contract dict
    - A contract dict directly (has "expiry", "strike", "right" keys)
    - A no-trade signal dict (no "contract" key, or "contract" is None)
    """
    if isinstance(outcome, Exception):
        return {
            "state": "error",
            "error": str(outcome),
        }

    # Check if it's a contract dict directly (has expiry/strike/right)
    if outcome.get("expiry") is not None and outcome.get("strike") is not None:
        c = outcome
    elif outcome.get("contract"):
        c = outcome["contract"]
    else:
        return {
            "state": "no_trade",
            "reason": outcome.get("no_trade_reason", "unknown"),
            "label": outcome.get("label", "No trade"),
            "no_trade_note": NO_TRADE_NOTE,
        }

    # Contract dict uses "entry_fill" not "entry", "right" for CE/PE
    opt_type = c.get("right") or c.get("type") or "CE"
    entry = c.get("entry_fill") or c.get("entry")
    stop = c.get("stop_premium") or c.get("stop")
    target = c.get("target_premium") or c.get("target")
    max_loss = c.get("max_loss_inr")
    lot = c.get("lot") or c.get("lots")
    return {
        "state": "trade",
        "selection": {
            "contract": f"{c['expiry']} {c['strike']} {opt_type}",
            "expiry": c["expiry"],
            "strike": c["strike"],
            "right": opt_type,
            "entry_fill": entry,
            "lot": lot,
            "stop_premium": stop,
            # The selector already priced these. Recomputing them here used to
            # show max_loss as the stop and a required move against the ticket
            # cost, which is a different (and much smaller) number than the
            # move the option premium itself must make.
            "stop_loss_inr": c.get("stop_loss_inr", max_loss),
            "target_premium": target,
            "net_target_inr": c.get("net_target_inr", 0),
            "charges": {"total": c.get("cost_inr", 0)},
            "required_move_pct": c.get("required_move_pct", 0),
            "max_loss_inr": max_loss,
        },
        "reasons": outcome.get("reasons", []),
    }


def undecided_card(refusal: str) -> dict[str, Any]:
    return {"state": "undecided", "refusal": refusal, "no_trade_note": NO_TRADE_NOTE}


def ledger_card(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(rows, list):
        raise ValueError("rows must be a list of settle() rows")
    priced = []
    for index, row in enumerate(rows):
        missing = [
            key
            for key in ("entry_fill", "exit_fill", "gross_pnl_inr", "net_pnl_inr", "max_loss_inr", "charges")
            if key not in row
        ]
        if missing:
            raise ValueError(f"ledger row {index} is missing {', '.join(missing)}")
        priced.append(row)

    net = sum(float(r["net_pnl_inr"]) for r in priced)
    charges = sum(float(r["charges"]["total"]) for r in priced)
    return {
        "rows": priced,
        "trade_count": len(priced),
        "net_total": net,
        "charges_total": charges,
        "gross_total": net + charges,
        "wins": sum(1 for r in priced if r["net_pnl_inr"] > 0),
        "losses": sum(1 for r in priced if r["net_pnl_inr"] < 0),
    }


def model_comparison(entries: list[dict[str, Any]] | None) -> dict[str, Any]:
    entries = list(entries or [])
    if not entries:
        return {
            "state": "pending",
            "rows": [],
            "verdict": MODEL_PENDING,
            "note": MODEL_NOTE,
            "baseline": None,
        }

    baseline = next((e for e in entries if e.get("role") == BASELINE_ROLE), None)
    rows = [e for e in entries if e.get("role") != BASELINE_ROLE]

    if baseline is None:
        return {
            "state": "no_baseline",
            "rows": rows,
            "verdict": MODEL_NO_BASELINE,
            "note": MODEL_NOTE,
            "baseline": None,
        }

    def expectancy(entry: dict[str, Any]) -> float | None:
        trades = entry.get("trades") or 0
        if not trades:
            return None
        return entry.get("net_expectancy")

    base_exp = expectancy(baseline)
    if base_exp is None:
        return {
            "state": "no_baseline",
            "rows": rows,
            "verdict": MODEL_NO_BASELINE,
            "note": MODEL_NOTE,
            "baseline": baseline,
        }

    scored = [e for e in rows if expectancy(e) is not None]
    if not scored:
        return {
            "state": "pending",
            "rows": rows,
            "verdict": MODEL_PENDING,
            "note": MODEL_NOTE,
            "baseline": baseline,
        }

    winners = [e for e in scored if float(expectancy(e)) > base_exp]
    return {
        "state": "edge" if winners else "no_edge",
        "rows": rows,
        "winners": [e["name"] for e in winners],
        "baseline": baseline,
        "baseline_expectancy": base_exp,
        "verdict": MODEL_EDGE if winners else MODEL_NO_EDGE,
        "note": MODEL_NOTE,
    }


def _signed_rupees(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{'+' if value >= 0 else '−'}₹{abs(value):,.0f}"


def _pct(value: float) -> str:
    return f"{value:.1f}%"


def _rupees(value: float | None) -> str:
    return "—" if value is None else f"₹{value:,.2f}"


def _premium(value: float | None) -> str:
    return "—" if value is None else f"₹{value:,.2f}"


def _label(name: str) -> str:
    return html.escape(name.replace("_", " "))


def _bar(ratio: float) -> str:
    return f"{min(max(ratio, 0.0), 100.0):.4f}%"


# Flux Animation Canvas Component
FLUX_CANVAS_JS = r"""
// Flux Animation — Money Flow Particles + Momentum Vectors
// Pure vanilla JS, no dependencies, reduced-motion support

class FluxAnimation {
    constructor(canvas, config) {
        this.canvas = canvas;
        this.ctx = canvas.getContext('2d');
        this.config = config;
        this.particles = [];
        this.momentum = 0; // -1 to 1
        this.bias = 'neutral';
        this.running = false;
        this.lastFrame = 0;
        this.dpr = window.devicePixelRatio || 1;
        this.resize();
        window.addEventListener('resize', () => this.resize());
    }

    resize() {
        const rect = this.canvas.getBoundingClientRect();
        this.width = rect.width * this.dpr;
        this.height = rect.height * this.dpr;
        this.canvas.width = this.width;
        this.canvas.height = this.height;
        this.ctx.scale(this.dpr, this.dpr);
        this.initParticles();
    }

    initParticles() {
        const count = this.config.particleCount || 200;
        this.particles = [];
        for (let i = 0; i < count; i++) {
            this.particles.push({
                x: Math.random() * this.canvas.clientWidth,
                y: Math.random() * this.canvas.clientHeight,
                vx: (Math.random() - 0.5) * 0.5,
                vy: (Math.random() - 0.5) * 0.5,
                size: 1 + Math.random() * 2,
                alpha: 0.3 + Math.random() * 0.4,
                hue: 120 + Math.random() * 60, // green base
            });
        }
    }

    setMomentum(momentum, bias) {
        this.momentum = Math.max(-1, Math.min(1, momentum));
        this.bias = bias;
    }

    setConfig(config) {
        this.config = { ...this.config, ...config };
    }

    start() {
        if (this.running) return;
        this.running = true;
        this.lastFrame = performance.now();
        this.animate();
    }

    stop() {
        this.running = false;
    }

    animate() {
        if (!this.running) return;
        const now = performance.now();
        const dt = Math.min((now - this.lastFrame) / 1000, 0.1); // cap dt
        this.lastFrame = now;

        // Reduced motion check
        if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
            this.drawStatic();
            requestAnimationFrame(() => this.animate());
            return;
        }

        this.update(dt, now);
        this.draw();
        requestAnimationFrame(() => this.animate());
    }

    update(dt, now) {
        const flowSpeed = (this.config.flowSpeed || 1.0) * 50; // px/sec
        const momentumForce = this.momentum * flowSpeed;

        for (const p of this.particles) {
            // Apply momentum as directional force
            p.vx += momentumForce * dt * 0.01;
            p.vy += (Math.random() - 0.5) * 10 * dt;

            // Damping
            p.vx *= 0.99;
            p.vy *= 0.99;

            // Update position
            p.x += p.vx * dt;
            p.y += p.vy * dt;

            // Wrap around edges
            const w = this.canvas.clientWidth;
            const h = this.canvas.clientHeight;
            if (p.x < 0) p.x = w;
            if (p.x > w) p.x = 0;
            if (p.y < 0) p.y = h;
            if (p.y > h) p.y = 0;

            // Color based on bias
            if (this.bias === 'bullish' || this.bias === 'strong_bullish') {
                p.hue = 120 + Math.sin(now / 1000) * 20; // green
            } else if (this.bias === 'bearish' || this.bias === 'strong_bearish') {
                p.hue = 0 + Math.sin(now / 1000) * 20; // red
            } else {
                p.hue = 45 + Math.sin(now / 1000) * 30; // amber/neutral
            }
        }
    }

    draw() {
        const ctx = this.ctx;
        const w = this.canvas.clientWidth;
        const h = this.canvas.clientHeight;

        // Clear with trail effect
        ctx.fillStyle = 'rgba(15, 17, 21, 0.15)'; // var(--bg) with alpha
        ctx.fillRect(0, 0, w, h);

        // Draw momentum vector indicator
        if (Math.abs(this.momentum) > 0.1) {
            const cx = w / 2;
            const cy = h / 2;
            const len = Math.min(w, h) * 0.3 * Math.abs(this.momentum);
            const angle = this.momentum > 0 ? -Math.PI / 2 : Math.PI / 2; // up or down

            ctx.save();
            ctx.translate(cx, cy);
            ctx.rotate(angle);
            ctx.strokeStyle = this.momentum > 0 ? 'var(--good)' : 'var(--bad)';
            ctx.lineWidth = 3;
            ctx.setLineDash([10, 5]);
            ctx.beginPath();
            ctx.moveTo(0, 0);
            ctx.lineTo(0, -len);
            ctx.stroke();
            ctx.restore();
        }

        // Draw particles
        for (const p of this.particles) {
            ctx.beginPath();
            ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
            ctx.fillStyle = `hsla(${p.hue}, 70%, 50%, ${p.alpha})`;
            ctx.fill();
        }
    }

    drawStatic() {
        // Static frame for reduced motion
        const ctx = this.ctx;
        const w = this.canvas.clientWidth;
        const h = this.canvas.clientHeight;
        ctx.fillStyle = 'var(--bg)';
        ctx.fillRect(0, 0, w, h);

        // Draw bias indicator
        ctx.font = '14px system-ui';
        ctx.fillStyle = 'var(--muted)';
        ctx.textAlign = 'center';
        ctx.fillText(`Market Bias: ${this.bias}`, w / 2, h / 2);
    }
}

// Initialize on load
document.addEventListener('DOMContentLoaded', () => {
    const canvas = document.getElementById('flux-canvas');
    if (!canvas) return;

    const config = JSON.parse(canvas.dataset.config || '{}');
    window.fluxAnimation = new FluxAnimation(canvas, config);
    window.fluxAnimation.start();
});

// Expose update function for signals.json data
window.updateFlux = function(momentum, bias, config) {
    if (window.fluxAnimation) {
        window.fluxAnimation.setMomentum(momentum, bias);
        if (config) window.fluxAnimation.setConfig(config);
    }
};
"""

# Flux Canvas HTML
FLUX_CANVAS_HTML = """
<div class="flux-container">
    <canvas id="flux-canvas" data-config='{config_json}' aria-label="Market momentum flux animation" role="img"></canvas>
    <div class="flux-overlay">
        <div class="flux-bias" id="flux-bias">Loading...</div>
        <div class="flux-momentum" id="flux-momentum">Momentum: <span id="momentum-value">0.00</span></div>
    </div>
</div>
"""


def _contract_body(card: dict[str, Any]) -> str:
    if card["state"] == "undecided":
        return f"""<section class="card">
    <h2>Undecided</h2>
    <p class="fig">{html.escape(card['refusal'])}</p>
    <p class="note">No candidate was examined, so nothing was rejected and no expectancy exists for this session.</p>
</section>"""

    if card["state"] == "error":
        return f"""<section class="card">
    <h2>Error</h2>
    <p class="fig">{html.escape(card['error'])}</p>
</section>"""

    if card["state"] == "no_trade":
        return f"""<section class="card">
    <h2>No Trade</h2>
    <p class="fig">{html.escape(card.get('label', 'No trade'))}</p>
    <p class="note">{html.escape(card.get('no_trade_note', NO_TRADE_NOTE))}</p>
    <p class="note">Reason: {html.escape(card.get('reason', 'unknown'))}</p>
</section>"""

    s = card["selection"]
    cells = [
        ("Contract", html.escape(str(s["contract"]))),
        ("Expiry", f"{html.escape(str(s['expiry']))} &middot; {s.get('dte', '?')} DTE"),
        ("Entry", f"{_premium(s['entry_fill'])} &times; lot {s['lot']}"),
        ("Stop", f"{_premium(s['stop_premium'])} &middot; {_signed_rupees(-s['stop_loss_inr'])} at risk"),
        ("Target", f"{_premium(s['target_premium'])} &middot; {_signed_rupees(s['net_target_inr'])} net"),
        ("Round-trip charges", _rupees(s["charges"]["total"])),
    ]
    grid = "".join(
        f"<div class=\"pair\"><dt>{name}</dt><dd>{value}</dd></div>" for name, value in cells
    )
    return f"""<section class="card">
    <h2>Contract</h2>
    <dl class="grid2">{grid}</dl>
    <p class="fig watch">Max loss {_rupees(s['max_loss_inr'])}</p>
    <p class="note">Premium plus the round trip. The premium must rise
       {_pct(s['required_move_pct'])} to reach the target &mdash; the further
       out-of-the-money the strike, the larger that move, and the more it stops
       being a system.</p>
</section>"""


def _ledger_body(ledger: dict[str, Any]) -> str:
    if not ledger["trade_count"]:
        return """<section class="card">
    <h2>Ledger</h2>
    <p class="fig">—</p>
    <p class="note">No trades recorded yet.</p>
</section>"""

    running = 0.0
    lines = []
    for r in ledger["rows"]:
        running += float(r["net_pnl_inr"])
        lines.append(
            "<tr>"
            f"<td>{html.escape(str(r.get('date', '—')))}</td>"
            f"<td>{html.escape(str(r.get('symbol', '—')))}</td>"
            f"<td class=\"num\">{_premium(r['entry_fill'])}</td>"
            f"<td class=\"num\">{_premium(r['exit_fill'])}</td>"
            f"<td class=\"num\">{_signed_rupees(r['gross_pnl_inr'])}</td>"
            f"<td class=\"num\">{_rupees(r['charges']['total'])}</td>"
            f"<td class=\"num\">{_signed_rupees(r['net_pnl_inr'])}</td>"
            f"<td class=\"num\">{_signed_rupees(running)}</td>"
            "</tr>"
        )

    return f"""<section class="card">
    <h2>Ledger</h2>
    <table>
        <thead><tr><th>Date</th><th>Contract</th><th class="num">In</th>
            <th class="num">Out</th><th class="num">Gross</th><th class="num">Charges</th>
            <th class="num">Net</th><th class="num">Running</th></tr></thead>
        <tbody>{''.join(lines)}</tbody>
    </table>
    <p class="note">{ledger['trade_count']} trade(s) &middot;
        {ledger['wins']} won, {ledger['losses']} lost &middot;
        charges {_rupees(ledger['charges_total'])}</p>
    <p class="fig headline">Net {_signed_rupees(ledger['net_total'])}</p>
</section>"""


def _model_body(comparison: dict[str, Any]) -> str:
    if comparison["state"] in ("pending", "no_baseline"):
        return f"""<section class="card">
    <h2>Model Comparison</h2>
    <p class="fig">{html.escape(comparison['verdict'])}</p>
    <p class="note">{html.escape(MODEL_NOTE)}</p>
</section>"""

    base = comparison["baseline"]
    base_exp = comparison["baseline_expectancy"]
    lines = [
        f"<tr><th scope=\"row\">{html.escape(str(base['name']))}"
        f" <span class=\"tag\">baseline</span></th>"
        f"<td class=\"num\">{base.get('trades', 0)}</td>"
        f"<td class=\"num\">{_signed_rupees(base_exp)}</td>"
        f"<td class=\"num\">control</td></tr>"
    ]
    for e in comparison["rows"]:
        trades = e.get("trades") or 0
        exp = e.get("net_expectancy") if trades else None
        verdict = (
            "&mdash;"
            if exp is None
            else ("beats baseline" if float(exp) > base_exp else "does not beat baseline")
        )
        lines.append(
            f"<tr><th scope=\"row\">{html.escape(str(e['name']))}</th>"
            f"<td class=\"num\">{trades}</td>"
            f"<td class=\"num\">{_signed_rupees(exp)}</td>"
            f"<td class=\"num\">{verdict}</td></tr>"
        )

    return f"""<section class="card">
    <h2>Model Comparison</h2>
    <table>
        <thead><tr><th>Model</th><th class="num">Trades</th>
            <th class="num">Net Expectancy</th><th class="num">After Charges</th></tr></thead>
        <tbody>{''.join(lines)}</tbody>
    </table>
    <p class="verdict {'ok' if comparison['state'] == 'edge' else 'bad'}">
        {html.escape(comparison['verdict'])}</p>
</section>"""


def _sparkline_body(points: list[dict[str, Any]] | None) -> str:
    """Inline SVG of the recent close series — no library, no external asset."""
    if not points or len(points) < 2:
        return ""
    closes = []
    for point in points:
        try:
            closes.append(float(point["close"]))
        except (KeyError, TypeError, ValueError):
            continue
    if len(closes) < 2:
        return ""
    low, high = min(closes), max(closes)
    span = (high - low) or 1.0
    coords = " ".join(
        f"{i * 300 / (len(closes) - 1):.1f},{55 - (c - low) / span * 45:.1f}"
        for i, c in enumerate(closes)
    )
    last_x = 300.0
    last_y = 55 - (closes[-1] - low) / span * 45
    return f"""
    <section class="card sparkline-card">
        <h2>Nifty — last {len(closes)} sessions</h2>
        <svg class="sparkline" viewBox="0 0 300 64" role="img"
             aria-label="Nifty close over the last {len(closes)} sessions">
            <polyline points="{coords}" fill="none" stroke="var(--accent)" stroke-width="2" />
            <circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="3" fill="var(--good)" />
        </svg>
        <p class="note">Latest {html.escape(str(points[-1].get('date', '')))} · close {closes[-1]:.2f}</p>
    </section>
    """


def _chart_body(reading: dict[str, Any] | None) -> str:
    """Dark candlestick chart with structure zones — inline SVG, no library."""
    if not reading or reading.get("state") != "ok":
        return ""
    candles = reading.get("candles", [])
    if len(candles) < 2:
        return ""
    prices = [float(c["high"]) for c in candles] + [float(c["low"]) for c in candles]
    low, high = min(prices), max(prices)
    for zone in reading.get("zones", []):
        prices.extend([float(zone["low"]), float(zone["high"])])
        low, high = min(prices), max(prices)
    span = (high - low) or 1.0
    width, height, top, bottom = 600.0, 220.0, 10.0, 196.0

    def y(price: float) -> float:
        return top + (high - float(price)) / span * (bottom - top)

    parts = []
    for zone in reading.get("zones", []):
        lo, hi = y(float(zone["high"])), y(float(zone["low"]))
        colour = "var(--good)" if zone.get("kind") == "bullish" else "var(--bad)"
        parts.append(
            f'<rect x="0" y="{lo:.1f}" width="{width:.0f}" height="{max(1.0, hi - lo):.1f}" '
            f'fill="{colour}" opacity="0.10" />'
        )
    for level in reading.get("levels", []):
        line_y = y(float(level["price"]))
        parts.append(
            f'<line x1="0" y1="{line_y:.1f}" x2="{width:.0f}" y2="{line_y:.1f}" '
            'stroke="var(--muted)" stroke-width="1" stroke-dasharray="4 4" opacity="0.6" />'
        )
    step = width / len(candles)
    body_w = max(2.0, step * 0.6)
    for i, candle in enumerate(candles):
        x = i * step + step / 2
        o, c = float(candle["open"]), float(candle["close"])
        colour = "var(--good)" if c >= o else "var(--bad)"
        parts.append(
            f'<line x1="{x:.1f}" y1="{y(float(candle["high"])):.1f}" '
            f'x2="{x:.1f}" y2="{y(float(candle["low"])):.1f}" stroke="{colour}" stroke-width="1" />'
        )
        top_y, bot_y = y(max(o, c)), y(min(o, c))
        parts.append(
            f'<rect x="{x - body_w / 2:.1f}" y="{top_y:.1f}" width="{body_w:.1f}" '
            f'height="{max(1.0, bot_y - top_y):.1f}" fill="{colour}" />'
        )
    first = html.escape(str(candles[0].get("date", "")))
    last = html.escape(str(candles[-1].get("date", "")))
    zone_count = len(reading.get("zones", []))
    return f"""
    <section class="card chart-card">
        <h2>Nifty structure — {first} to {last}</h2>
        <svg class="candle-chart" viewBox="0 0 {width:.0f} 220" role="img"
             aria-label="Daily candlestick chart with structure zones">
            {''.join(parts)}
        </svg>
        <p class="note">Daily bars · {zone_count} live structure zone(s) · visual only, not a trade signal</p>
    </section>
    """


def _gauges_body(reading: dict[str, Any] | None) -> str:
    """Radial momentum gauge and breadth dial from the flux reading."""
    if not reading:
        return ""
    score = reading.get("momentum_score")
    breadth = reading.get("breadth")
    circumference = 2 * 3.14159 * 26

    def dial(value: float | None, label: str) -> str:
        if value is None:
            return f'<div class="dial"><span>{label}</span><b>n/a</b></div>'
        fraction = max(0.0, min(1.0, value))
        dash = circumference * fraction
        return (
            '<div class="dial"><svg viewBox="0 0 64 64" role="img" '
            f'aria-label="{label}"><circle cx="32" cy="32" r="26" '
            'fill="none" stroke="var(--line)" stroke-width="6" />'
            f'<circle cx="32" cy="32" r="26" fill="none" stroke="var(--accent)" '
            f'stroke-width="6" stroke-dasharray="{dash:.1f} {circumference:.1f}" '
            'transform="rotate(-90 32 32)" /></svg>'
            f'<span>{label}</span><b>{fraction * 100:.0f}%</b></div>'
        )

    momentum = (float(score) + 1.0) / 2.0 if isinstance(score, (int, float)) else None
    return f"""
    <section class="card gauge-card">
        <h2>Flow gauges</h2>
        <div class="dials">
            {dial(momentum, 'Momentum')}
            {dial(float(breadth) if breadth is not None else None, 'Breadth')}
        </div>
    </section>
    """


def _flux_body(reading: dict[str, Any] | None) -> str:
    """Trend and money-flow readout for one update."""
    if not reading:
        return ""
    direction = str(reading.get("direction", "unknown"))
    trend = str(reading.get("trend", "unknown"))
    score = reading.get("momentum_score")
    score_text = f"{float(score):+.2f}" if isinstance(score, (int, float)) else "n/a"
    width = max(0.0, min(100.0, (float(score) + 1.0) * 50.0)) if isinstance(score, (int, float)) else 50.0
    rows = []
    for key, label in (("breadth", "Breadth"), ("volume_ratio", "Volume ratio"),
                       ("put_call_ratio", "Put/Call ratio"), ("oi_change", "OI change")):
        value = reading.get(key)
        if value is not None:
            rows.append(f"<tr><th>{label}</th><td>{html.escape(str(value))}</td></tr>")
    known = "Measured" if reading.get("flow_known") else "NO FLOW DATA"
    return f"""
    <div class="flux-readout">
        <p class="flow-heading {html.escape(direction)}">
            Money flow: {html.escape(direction.replace('_', ' '))} · {known}</p>
        <p class="flow-score">Momentum {html.escape(score_text)} · trend {html.escape(trend)}</p>
        <div class="flow-bar"><span style="width: {width:.1f}%"></span></div>
        <table>{''.join(rows)}</table>
    </div>
    """


def _signals_body(signals_json: dict[str, Any]) -> str:
    """Render the two updates side by side."""
    day_data = signals_json["days"][0] if signals_json.get("days") else {}
    updates = day_data.get("updates", [])

    cards = []
    for u in updates:
        slot = u.get("slot", "?")
        slot_time = u.get("slot_time", "?")
        if u.get("published") is False:
            cards.append(f"""
            <div class="update-card missing">
                <h3>{html.escape(slot)} {html.escape(slot.capitalize())}</h3>
                <p class="fig">Not published yet</p>
                <p class="note">This slot has no recorded update.</p>
            </div>
            """)
            continue
        decision = u.get("decision", "no_trade")
        label = u.get("label", "No trade")
        contract = u.get("contract")

        bias_class = {
            "bullish": "bias-bullish",
            "bearish": "bias-bearish",
            "strong_bullish": "bias-strong-bullish",
            "strong_bearish": "bias-strong-bearish",
            "neutral": "bias-neutral",
            "no_trade": "bias-neutral",
        }.get(decision, "bias-neutral")

        contract_html = ""
        if contract:
            contract_html = f"""
            <div class="contract-summary">
                <div class="pair"><dt>Expiry</dt><dd>{html.escape(contract['expiry'])}</dd></div>
                <div class="pair"><dt>Strike</dt><dd>{html.escape(str(contract['strike']))} {html.escape(str(contract['type']))}</dd></div>
                <div class="pair"><dt>Entry</dt><dd>{_premium(contract['entry'])} x {html.escape(str(contract['lots']))} lots</dd></div>
                <div class="pair"><dt>Stop</dt><dd>{_premium(contract['stop'])}</dd></div>
                <div class="pair"><dt>Target</dt><dd>{_premium(contract['target'])}</dd></div>
                <div class="pair"><dt>Max Loss</dt><dd>{_rupees(contract['max_loss_inr'])}</dd></div>
            </div>
            """

        cards.append(f"""
        <div class="update-card {bias_class}">
            <h3>{slot_time} {slot.capitalize()}</h3>
            <p class="fig {bias_class}">{html.escape(label)}</p>
            <p class="note">{html.escape(u.get('basis', ''))}</p>
            {_flux_body(u.get('flux'))}
            {contract_html}
            <details class="indicators">
                <summary>Indicators</summary>
                <table>{''.join(f'<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>' for k, v in u.get('indicators', []))}</table>
            </details>
            <details class="gate">
                <summary>Gate Results</summary>
                <table>{''.join(f'<tr><td>{html.escape(g["rule"])}</td><td>{"✓" if g["pass"] else "✗"}</td><td>{html.escape(g.get("detail", ""))}</td></tr>' for g in u.get('gate', []))}</table>
            </details>
        </div>
        """)

    return f"""
    <section class="card signals-grid">
        <h2>Market Status — {day_data.get('date', 'Today')}</h2>
        <div class="signals-container">
            {''.join(cards)}
        </div>
    </section>
    """


def _suggestion_body(item: dict[str, Any] | None) -> str:
    """Index-level paper suggestion (points, not premium, no fill)."""
    if not item or item.get("state") != "paper_suggestion":
        return ""
    return f"""
    <section class="card suggestion-card">
        <h2>Paper suggestion — index points</h2>
        <p class="fig">Entry {html.escape(str(item.get('entry', 'n/a')))} ·
            Stop {html.escape(str(item.get('stop', 'n/a')))} ·
            Target {html.escape(str(item.get('target', 'n/a')))}</p>
        <p class="note">Bias {html.escape(str(item.get('decision', 'n/a')))} ·
            R:R {html.escape(str(item.get('reward_to_risk', 'n/a')))} ·
            {html.escape(str(item.get('basis', '')))}</p>
    </section>
    """


def _live_body(live: dict[str, Any] | None) -> str:
    """Live NSE cash-market snapshot (observation only, 1-3 min delayed)."""
    if not live or live.get("state") != "ok":
        return ""
    nifty = live.get("nifty", {})
    try:
        last = float(nifty.get("last", 0.0))
        change = float(nifty.get("percChange", 0.0))
    except (TypeError, ValueError):
        return ""
    rows = []
    for index in live.get("sector_indices", [])[:6]:
        name = str(index.get("indexName", ""))
        try:
            pct = float(index.get("percChange", 0.0))
        except (TypeError, ValueError):
            continue
        rows.append(
            f'<span class="sector-chip {"up" if pct >= 0 else "down"}">'
            f'{html.escape(name)} {pct:+.2f}%</span>'
        )
    breadth = live.get("breadth", {})
    return f"""
    <section class="card live-card">
        <h2 id="live-heading">Live cash market · {html.escape(str(live.get('timestamp', 'n/a')))}</h2>
        <p class="fig {"bias-bullish" if change >= 0 else "bias-bearish"}" id="live-fig">
            Nifty {last:.2f} · {change:+.2f}%</p>
        <p class="note" id="live-note">Advances {html.escape(str(breadth.get('rose', 'n/a')))} ·
            declines {html.escape(str(breadth.get('fell', 'n/a')))} · NSE feed 1-3 min delayed,
            research only</p>
        <div class="sector-chips" id="live-chips">{''.join(rows)}</div>
    </section>
    """


def _sector_body(reading: dict[str, Any] | None) -> str:
    """Leader/laggard chips from NSE index closes (visual, not a gate)."""
    if not reading or reading.get("state") != "ok":
        return ""
    def chips(rows: list[dict[str, Any]]) -> str:
        out = []
        for row in rows:
            value = float(row.get("vs_benchmark_pct", 0.0))
            # Heat: magnitude drives the visual weight, not a trading rule.
            weight = min(1.0, abs(value) / 2.0)
            out.append(
                f'<span class="sector-chip {"up" if value >= 0 else "down"}" '
                f'style="--heat:{weight:.2f}">'
                f'{html.escape(str(row.get("name", "")))} '
                f'{value:+.2f}%</span>'
            )
        return "".join(out)
    return f"""
    <section class="card sector-map">
        <h2>Relative strength vs {html.escape(str(reading.get('benchmark', 'NIFTY 50')))}</h2>
        <p class="note">Leaders</p><div class="sector-chips">{chips(reading.get('leaders', []))}</div>
        <p class="note">Laggards</p><div class="sector-chips">{chips(reading.get('laggards', []))}</div>
    </section>
    """


def _config_panel(policy: dict[str, Any]) -> str:
    """Runtime configuration panel for capital/loss cap."""
    from . import trading
    cfg = trading.load_trading()
    target = trading.require(cfg, "execution.target_inr")
    stop = trading.require(cfg, "execution.stop_pct")
    slippage = trading.require(cfg, "execution.slippage_inr")
    capital = policy.get("capital", {}).get("paper_capital_inr", 100000)
    loss_cap = policy.get("live", {}).get("default_total_loss_rupee_cap", 30000)

    return f"""
    <section class="card config-panel">
        <h2>Configuration</h2>
        <div class="config-grid">
            <div class="config-item">
                <label for="capital-input">Paper Capital (INR)</label>
                <input type="number" id="capital-input" value="{capital:,.0f}" min="10000" step="10000">
                <p class="note">Changing capital rescales all percentage limits.</p>
            </div>
            <div class="config-item">
                <label for="loss-cap-input">Total Loss Cap (INR)</label>
                <input type="number" id="loss-cap-input" value="{loss_cap:,.0f}" min="5000" step="5000">
                <p class="note">Default 30% of capital. Kill switch — never resets.</p>
            </div>
            <div class="config-item">
                <label for="target-input">Target INR / Trade</label>
                <input type="number" id="target-input" value="{target:g}" min="100" step="50">
            </div>
            <div class="config-item">
                <label for="stop-input">Stop Loss %</label>
                <input type="number" id="stop-input" value="{stop:g}" min="0.01" max="0.5" step="0.005">
            </div>
            <div class="config-item">
                <label for="slippage-input">Slippage INR / Point</label>
                <input type="number" id="slippage-input" value="{slippage:g}" min="0" step="0.1">
            </div>
        </div>
        <button id="apply-config" class="btn-primary">Apply & Recompute</button>
        <p class="note" id="config-status"></p>
    </section>
    """


# Main Stylesheet (includes flux animation styles)
STYLE = """
:root {
    color-scheme: light dark;
    --bg: #0f1115; --panel: #171a21; --line: #262b35;
    --ink: #e8eaf0; --muted: #99a1b3; --accent: #6ea8fe; --warn: #f0a44a;
    --bad: #f2686a; --good: #5fca8b;
}
@media (prefers-color-scheme: light) {
    :root {
        --bg: #f6f7f9; --panel: #ffffff; --line: #e2e5ea;
        --ink: #1a1d23; --muted: #5c6472; --accent: #2f6feb; --warn: #a96a12;
        --bad: #c2373a; --good: #1f8a52;
    }
}
* { box-sizing: border-box; }
body {
    margin: 0; padding: 2rem 1rem; background: var(--bg); color: var(--ink);
    font: 14px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    -webkit-font-smoothing: antialiased;
}
main { max-width: 100%; margin: 0 auto; padding: 0 1rem; }
h1 { font-size: 1.5rem; letter-spacing: -0.01em; margin: 0 0 .25rem; }
h2 { font-size: .8rem; letter-spacing: .08em; text-transform: uppercase;
      color: var(--muted); margin: 1.5rem 0 .75rem; font-weight: 600; }
h3 { font-size: 1rem; margin: 0 0 .5rem; }
.sub { color: var(--muted); margin: 0 0 1.5rem; }
.grid { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); }
.config-grid { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: .6rem; padding: 1rem; }
.card > h2 { margin-bottom: .5rem; }
.fig { font-size: 1.5rem; font-weight: 600; letter-spacing: -0.02em;
        font-variant-numeric: tabular-nums; line-height: 1.1; }
.fig.headline { color: var(--accent); }
.fig.watch { color: var(--warn); }
.bias-bullish { color: var(--good); }
.bias-bearish { color: var(--bad); }
.bias-strong-bullish { color: var(--good); font-weight: 700; }
.bias-strong-bearish { color: var(--bad); font-weight: 700; }
.bias-neutral { color: var(--muted); }
.unit { font-size: .75rem; color: var(--muted); font-weight: 400; letter-spacing: 0; }
.note { color: var(--muted); font-size: .78rem; margin: .4rem 0 0; }
.tag { display: inline-block; font-size: .62rem; letter-spacing: .06em;
        text-transform: uppercase; color: var(--muted); border: 1px solid var(--line);
        border-radius: 999px; padding: .1rem .4rem; margin-top: .3rem; }
.verdict { margin-top: .75rem; font-size: .8rem; }
.verdict.ok { color: var(--good); }
.verdict.bad { color: var(--bad); }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: .3rem .5rem; border-bottom: 1px solid var(--line);
          font-weight: 400; font-size: .82rem; }
th { color: var(--muted); }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
.empty { color: var(--muted); }
.meter { height: .3rem; background: var(--line); border-radius: 999px; overflow: hidden; margin-top: .6rem; }
.meter > span { display: block; height: 100%; background: var(--warn); border-radius: 999px; }
.books { display: grid; gap: 1rem; grid-template-columns: 1fr 1fr; }
@media (max-width: 40rem) { .books { grid-template-columns: 1fr; } }
.warned { color: var(--muted); }

/* Flux Animation */
.flux-container {
    position: relative;
    width: 100%;
    height: 300px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: .6rem;
    overflow: hidden;
    margin-bottom: 1.5rem;
}
#flux-canvas {
    display: block;
    width: 100%;
    height: 100%;
    touch-action: none;
}
.flux-overlay {
    position: absolute;
    top: 1rem;
    left: 1rem;
    right: 1rem;
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    pointer-events: none;
    z-index: 10;
}
.flux-bias {
    font-size: 1.25rem;
    font-weight: 600;
    letter-spacing: -0.01em;
}
.flux-momentum {
    font-size: .85rem;
    color: var(--muted);
    background: rgba(15, 17, 21, 0.8);
    padding: .25rem .5rem;
    border-radius: 999px;
    backdrop-filter: blur(4px);
}
#momentum-value {
    font-variant-numeric: tabular-nums;
    font-weight: 600;
    color: var(--accent);
}

/* Signals Grid */
.signals-grid {
    overflow: visible;
}
.signals-container {
    display: grid;
    gap: 1rem;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
}
.update-card {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: .6rem;
    padding: 1rem;
    transition: border-color .2s, box-shadow .2s;
}
.update-card:hover {
    border-color: var(--accent);
    box-shadow: 0 4px 12px rgba(110, 168, 254, 0.15);
}
.update-card.bias-bullish { border-left: 4px solid var(--good); }
.update-card.bias-bearish { border-left: 4px solid var(--bad); }
.update-card.bias-strong-bullish { border-left: 4px solid var(--good); box-shadow: 0 0 20px rgba(95, 202, 139, 0.2); }
.update-card.bias-strong-bearish { border-left: 4px solid var(--bad); box-shadow: 0 0 20px rgba(242, 104, 106, 0.2); }
.update-card h3 { margin: 0 0 .5rem; font-size: .85rem; color: var(--muted); text-transform: uppercase; letter-spacing: .05em; }
.update-card .fig { font-size: 1.25rem; margin: .25rem 0; }
.update-card .note { font-size: .75rem; margin-bottom: .75rem; }
.suggestion-card .fig { font-variant-numeric: tabular-nums; }
.sparkline-card svg { width: 100%; height: 64px; display: block; }
.chart-card svg { width: 100%; height: auto; display: block; background: rgba(0, 0, 0, .12); border-radius: .4rem; }
.gauge-card .dials { display: flex; gap: 1.5rem; flex-wrap: wrap; }
.dial { display: flex; flex-direction: column; align-items: center; font-size: .78rem; color: var(--muted); }
.dial svg { width: 64px; height: 64px; }
.dial b { color: var(--text); font-variant-numeric: tabular-nums; }
.update-card.missing { opacity: .6; border-style: dashed; }
.sector-map .sector-chips { display: flex; flex-wrap: wrap; gap: .4rem; margin: .35rem 0 .7rem; }
.sector-chip { padding: calc(.25rem + var(--heat, 0) * .35rem) .6rem;
    border-radius: 1rem; font-size: calc(.78rem + var(--heat, 0) * .35rem);
    border: 1px solid var(--line); background: rgba(110, 168, 254, .05); font-variant-numeric: tabular-nums; }
.sector-chip.up { color: var(--good); border-color: rgba(95, 202, 139, .4); }
.sector-chip.down { color: var(--bad); border-color: rgba(242, 104, 106, .4); }
.flux-readout { margin: .5rem 0 .75rem; padding: .6rem .75rem; border: 1px solid var(--line); border-radius: .5rem; background: rgba(110, 168, 254, .04); }
.flow-heading { font-weight: 600; font-size: .9rem; margin: 0 0 .25rem; }
.flow-heading.bullish, .flow-heading.strong_bullish { color: var(--good); }
.flow-heading.bearish, .flow-heading.strong_bearish { color: var(--bad); }
.flow-score { font-size: .78rem; color: var(--muted); margin: 0 0 .4rem; font-variant-numeric: tabular-nums; }
.flow-bar { height: 6px; border-radius: 3px; background: var(--line); overflow: hidden; }
.flow-bar span { display: block; height: 100%; background: var(--accent); }
.flux-readout table { width: 100%; margin-top: .4rem; font-size: .78rem; }
.flux-readout th { text-align: left; color: var(--muted); font-weight: 400; }
.flux-readout td { text-align: right; font-variant-numeric: tabular-nums; }
.contract-summary { margin-top: .75rem; padding-top: .75rem; border-top: 1px solid var(--line); }
.contract-summary .pair { display: flex; gap: .5rem; margin: .25rem 0; font-size: .82rem; }
.contract-summary dt { color: var(--muted); min-width: 70px; }
.contract-summary dd { font-variant-numeric: tabular-nums; font-weight: 500; }
details.indicators, details.gate { margin-top: .75rem; font-size: .78rem; }
details summary { cursor: pointer; color: var(--muted); margin-bottom: .25rem; }
details table { font-size: .75rem; }
details th { text-align: left; color: var(--muted); width: 40%; }
details td { text-align: right; font-variant-numeric: tabular-nums; }

/* Config Panel */
.config-panel { margin-bottom: 1.5rem; }
.config-item { display: flex; flex-direction: column; gap: .25rem; }
.config-item label { font-size: .75rem; color: var(--muted); text-transform: uppercase; letter-spacing: .05em; }
.config-item input { padding: .5rem .75rem; background: var(--bg); border: 1px solid var(--line); border-radius: .4rem; color: var(--ink); font-size: .9rem; }
.config-item input:focus { outline: none; border-color: var(--accent); }
.btn-primary { margin-top: 1rem; padding: .6rem 1.25rem; background: var(--accent); color: #0f1115; border: none; border-radius: .4rem; font-weight: 600; cursor: pointer; transition: background .2s; }
.btn-primary:hover { background: #5a9bf5; }
@media (prefers-color-scheme: light) { .btn-primary { color: #fff; } }

/* Grid2 for contract card */
.grid2 { display: grid; gap: .4rem .8rem; grid-template-columns: auto 1fr; }
.pair { display: contents; }
.pair dt { color: var(--muted); }
.pair dd { margin: 0; font-variant-numeric: tabular-nums; }

/* Responsive */
@media (max-width: 40rem) {
    .flux-container { height: 220px; }
    .signals-container { grid-template-columns: 1fr; }
    .config-grid { grid-template-columns: 1fr; }
}
"""

def _document(title: str, heading: str, subtitle: str, body: str, extra_js: str = "") -> str:
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        f"<style>\n{STYLE}\n</style>\n"
        "</head>\n"
        "<body>\n"
        "<main>\n"
        f"  <h1>{html.escape(heading)}</h1>\n"
        f'  <p class="sub">{html.escape(subtitle)}</p>\n'
        f"{body}\n"
        "</main>\n"
        f"<script>\n{FLUX_CANVAS_JS}\n</script>\n"
        f"<script>\n{extra_js}\n</script>\n"
        "</body>\n"
        "</html>\n"
    )


def _panel_body(panel: dict[str, Any]) -> str:
    """The divergence sections, so the panel and the page render them identically."""
    counts = panel["counts"]
    reasons = {k: v for k, v in panel["reasons"].items() if v}
    breaching = not panel["discipline_ok"]
    override = panel["override_rate_pct"]

    reason_rows = "".join(
        f'<tr><th scope="row">{_label(code)}</th><td class="num">{n}</td></tr>'
        for code, n in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))
    ) or '<tr><td colspan="2" class="empty">No overrides recorded yet.</td></tr>'

    count_rows = "".join(
        f'<tr><th scope="row">{_label(name)}</th><td class="num">{counts[name]}</td></tr>'
        for name in ("followed", "skipped", "different_contract", "aligned_no_trade")
    )

    meter = (
        100.0 * panel["added_rate_pct"] / panel["added_limit_pct"]
        if panel["added_limit_pct"]
        else 0.0
    )
    cap_line = (
        "Within cap"
        if not breaching
        else "Over cap &mdash; " + html.escape("; ".join(panel["discipline_reasons"]))
    )
    meter_var = "--bad" if breaching else "--warn"

    return f"""  <section class="grid">
    <div class="card">
      <h2>Expectancy &middot; system</h2>
      <p class="fig headline">{_signed_rupees(panel['system_expectancy'])}</p>
      <p class="note">Per closed trade. This is the figure the gates judge.</p>
    </div>
    <div class="card">
      <h2>Expectancy &middot; discretionary</h2>
      <p class="fig">{_signed_rupees(panel['discretionary_expectancy'])}</p>
      <p class="note">Per closed trade.</p>
      <p class="tag">{html.escape(REPORT_ONLY)}</p>
    </div>
  </section>

  <section class="grid">
    <div class="card">
      <h2>Added &mdash; trades with no signal</h2>
      <p class="fig watch">{panel['added_count']}</p>
      <p class="note">{html.escape(ADDED_NOTE)}</p>
      <div class="meter" role="img" aria-label="Added-trade rate {_pct(panel['added_rate_pct'])} of {_pct(panel['added_limit_pct'])} allowed">
        <span style="width: {_bar(meter)}; background: var({meter_var})"></span>
      </div>
      <p class="note">{_pct(panel['added_rate_pct'])} of trading days, against a {_pct(panel['added_limit_pct'])} cap.</p>
      <p class="verdict {'bad' if breaching else 'ok'}">{cap_line}</p>
    </div>
    <div class="card">
      <h2>Override rate</h2>
      <p class="fig">{_pct(override)}</p>
      <p class="note">Share of decided rows that departed from the system. Reported, never capped:
         capping skips would penalise caution and destroy the honest rows that expose false positives.</p>
      <p class="note">{panel['trading_days']} trading days recorded.</p>
    </div>
  </section>

  <section class="books">
    <div class="card">
      <h2>Divergence counts</h2>
      <table>{count_rows}</table>
    </div>
    <div class="card">
      <h2>Reasons given</h2>
      <table>{reason_rows}</table>
    </div>
  </section>"""


def _json_for_script(value: Any) -> str:
    """JSON that cannot close the surrounding <script> or break its parser."""
    return (
        json.dumps(value)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_flux_page(page: dict[str, Any], signals_json: dict[str, Any], policy: dict[str, Any]) -> str:
    """Render the full market status page with flux animation."""
    config = page.get("flux_config", {})
    # Single-quoted HTML attribute: escape quotes and angle brackets so a
    # config value cannot break out of the attribute.
    config_json = html.escape(json.dumps(config), quote=True)

    # Flux canvas
    flux_html = FLUX_CANVAS_HTML.format(config_json=config_json)

    # Signals
    signals_html = _signals_body(signals_json)

    # Divergence panel
    panel = page.get("panel", {})
    panel_html = _panel_body(panel)

    # Contract card (from latest signal with contract)
    latest_contract = None
    days = signals_json.get("days") or [{}]
    for u in reversed(days[0].get("updates", [])):
        if u.get("contract"):
            latest_contract = u["contract"]
            break
    contract_html = _contract_body(contract_card({"contract": latest_contract} if latest_contract else {"state": "no_trade", "label": "No trade", "reason": "no_contract"}))

    # Ledger
    ledger_html = _ledger_body(page.get("ledger", {"rows": [], "trade_count": 0, "net_total": 0, "charges_total": 0, "gross_total": 0, "wins": 0, "losses": 0}))

    # Model comparison
    model_html = _model_body(page.get("model", {"state": "pending", "rows": [], "verdict": MODEL_PENDING, "note": MODEL_NOTE, "baseline": None}))

    # Config panel
    config_panel_html = _config_panel(policy)

    body = "\n".join([
        flux_html,
        _gauges_body(
            next((u.get("flux") for u in (signals_json.get("days") or [{}])[0].get("updates", [])
                  if u.get("published")), None)
        ),
        _sparkline_body(signals_json.get("sparkline")),
        _chart_body(signals_json.get("structure")),
        _live_body(signals_json.get("live")),
        _suggestion_body(signals_json.get("suggestion")),
        _sector_body(signals_json.get("sector")),
        signals_html,
        panel_html,
        contract_html,
        ledger_html,
        model_html,
        config_panel_html,
    ])

    # Extra JS for config panel and flux updates
    extra_js = f"""
// Config panel handler
document.getElementById('apply-config')?.addEventListener('click', () => {{
    const capital = parseFloat(document.getElementById('capital-input').value);
    const lossCap = parseFloat(document.getElementById('loss-cap-input').value);
    const target = parseFloat(document.getElementById('target-input').value);
    const stopPct = parseFloat(document.getElementById('stop-input').value);
    const slippage = parseFloat(document.getElementById('slippage-input').value);

    const status = document.getElementById('config-status');
    status.textContent = 'Recomputing...';
    status.style.color = 'var(--warn)';

    // Reload with new params
    const params = new URLSearchParams({{
        capital: capital,
        total_loss_cap: lossCap,
        target: target,
        stop_pct: stopPct,
        slippage: slippage,
    }});
    window.location.search = params.toString();
}});

// Load config from URL params
const urlParams = new URLSearchParams(window.location.search);
if (urlParams.has('capital')) {{
    document.getElementById('capital-input').value = urlParams.get('capital');
}}
if (urlParams.has('total_loss_cap')) {{
    document.getElementById('loss-cap-input').value = urlParams.get('total_loss_cap');
}}
if (urlParams.has('target')) {{
    document.getElementById('target-input').value = urlParams.get('target');
}}
if (urlParams.has('stop_pct')) {{
    document.getElementById('stop-input').value = urlParams.get('stop_pct');
}}
if (urlParams.has('slippage')) {{
    document.getElementById('slippage-input').value = urlParams.get('slippage');
}}

// Live refresh: re-read signals.json every 60s. All values are written with
// textContent, never innerHTML, so fetched data cannot inject markup.
const initialSignals = {_json_for_script(signals_json)};
function applySignals(signals) {{
    const day = signals?.days?.[0];
    const update = day?.updates?.find(u => u.slot === '12:00' || u.slot === 'check')
        || day?.updates?.[0];
    if (!update) return;
    const flux = update.flux || {{}};
    const momentum = flux.momentum_score;
    const direction = flux.direction || update.decision || 'neutral';
    if (typeof momentum === 'number' && Number.isFinite(momentum)) {{
        window.updateFlux?.(momentum, direction);
        const bias = document.getElementById('flux-bias');
        const value = document.getElementById('momentum-value');
        if (bias) bias.textContent = 'Bias: ' + String(direction).replaceAll('_', ' ');
        if (value) value.textContent = momentum.toFixed(3);
    }}
    document.querySelectorAll('.flow-heading').forEach(el => {{
        const known = flux.flow_known ? 'Measured' : 'NO FLOW DATA';
        el.textContent = 'Money flow: ' + String(direction).replaceAll('_', ' ') + ' · ' + known;
        el.className = 'flow-heading ' + String(direction).replace(/[^a-z_]/g, '');
    }});
    document.querySelectorAll('.flow-score').forEach(el => {{
        el.textContent = 'Momentum ' + (typeof momentum === 'number' ? (momentum >= 0 ? '+' : '') + momentum.toFixed(2) : 'n/a')
            + ' · trend ' + String(flux.trend || 'unknown');
    }});
}}
applySignals(initialSignals);

// True live updates come from the same-origin Pages Function every 30 seconds.
// It proxies NSE cm-market server-side because the browser cannot call NSE
// directly (CORS). All fetched values are written with textContent / DOM APIs.
function applyLive(live) {{
    if (!live || live.state !== 'ok') return;
    const fig = document.getElementById('live-fig');
    const note = document.getElementById('live-note');
    const heading = document.getElementById('live-heading');
    const chips = document.getElementById('live-chips');
    const nifty = live.nifty || {{}};
    const last = Number(nifty.last);
    const pct = Number(nifty.percChange);
    if (fig && Number.isFinite(last) && Number.isFinite(pct)) {{
        fig.textContent = 'Nifty ' + last.toFixed(2) + ' · ' + (pct >= 0 ? '+' : '') + pct.toFixed(2) + '%';
        fig.className = 'fig ' + (pct >= 0 ? 'bias-bullish' : 'bias-bearish');
    }}
    if (heading) heading.textContent = 'Live cash market · ' + String(live.timestamp || 'n/a');
    const breadth = live.breadth || {{}};
    if (note) note.textContent = 'Advances ' + String(breadth.rose ?? 'n/a') +
        ' · declines ' + String(breadth.fell ?? 'n/a') +
        ' · NSE feed 1-3 min delayed, research only';
    if (chips) {{
        chips.replaceChildren();
        for (const index of (live.sector_indices || []).slice(0, 8)) {{
            const pct = Number(index.percChange);
            if (!Number.isFinite(pct)) continue;
            const chip = document.createElement('span');
            chip.className = 'sector-chip ' + (pct >= 0 ? 'up' : 'down');
            chip.textContent = String(index.indexName || '') + ' ' +
                (pct >= 0 ? '+' : '') + pct.toFixed(2) + '%';
            chips.appendChild(chip);
        }}
    }}
}}
setInterval(() => {{
    fetch('/api/live', {{ cache: 'no-store' }})
        .then(r => r.ok ? r.json() : null)
        .then(live => {{ if (live) applyLive(live); }})
        .catch(() => {{}});
}}, 30000);

// Slower fallback keeps flux, structure and signals in sync with CI output.
setInterval(() => {{
    fetch('signals.json?ts=' + Date.now(), {{ cache: 'no-store' }})
        .then(r => r.ok ? r.json() : null)
        .then(s => {{ if (s) applySignals(s); }})
        .catch(() => {{}});
}}, 60000);
"""

    return _document(
        "Market Status — Nifty/Bank Nifty",
        "Market Status",
        "Flux visualization: money flow + momentum. Two updates/day. Paper only.",
        body,
        extra_js,
    )


# Minimal style for panel (no flux animation JS)
_PANEL_STYLE = """
:root {
    color-scheme: light dark;
    --bg: #0f1115; --panel: #171a21; --line: #262b35;
    --ink: #e8eaf0; --muted: #99a1b3; --accent: #6ea8fe; --warn: #f0a44a;
    --bad: #f2686a; --good: #5fca8b;
}
@media (prefers-color-scheme: light) {
    :root {
        --bg: #f6f7f9; --panel: #ffffff; --line: #e2e5ea;
        --ink: #1a1d23; --muted: #5c6472; --accent: #2f6feb; --warn: #a96a12;
        --bad: #c2373a; --good: #1f8a52;
    }
}
* { box-sizing: border-box; }
body {
    margin: 0; padding: 2rem 1rem; background: var(--bg); color: var(--ink);
    font: 14px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    -webkit-font-smoothing: antialiased;
}
main { max-width: 100%; margin: 0 auto; padding: 0 1rem; }
h1 { font-size: 1.5rem; letter-spacing: -0.01em; margin: 0 0 .25rem; }
h2 { font-size: .8rem; letter-spacing: .08em; text-transform: uppercase;
      color: var(--muted); margin: 1.5rem 0 .75rem; font-weight: 600; }
.sub { color: var(--muted); margin: 0 0 1.5rem; }
.grid { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: .6rem; padding: 1rem; }
.card > h2 { margin-bottom: .5rem; }
.fig { font-size: 1.5rem; font-weight: 600; letter-spacing: -0.02em;
        font-variant-numeric: tabular-nums; line-height: 1.1; }
.fig.headline { color: var(--accent); }
.fig.watch { color: var(--warn); }
.unit { font-size: .75rem; color: var(--muted); font-weight: 400; letter-spacing: 0; }
.note { color: var(--muted); font-size: .78rem; margin: .4rem 0 0; }
.tag { display: inline-block; font-size: .62rem; letter-spacing: .06em;
        text-transform: uppercase; color: var(--muted); border: 1px solid var(--line);
        border-radius: 999px; padding: .1rem .4rem; margin-top: .3rem; }
.verdict { margin-top: .75rem; font-size: .8rem; }
.verdict.ok { color: var(--good); }
.verdict.bad { color: var(--bad); }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: .3rem .5rem; border-bottom: 1px solid var(--line);
          font-weight: 400; font-size: .82rem; }
th { color: var(--muted); }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
.empty { color: var(--muted); }
.meter { height: .3rem; background: var(--line); border-radius: 999px; overflow: hidden; margin-top: .6rem; }
.meter > span { display: block; height: 100%; background: var(--warn); border-radius: 999px; }
.books { display: grid; gap: 1rem; grid-template-columns: 1fr 1fr; }
@media (max-width: 40rem) { .books { grid-template-columns: 1fr; } }
.warned { color: var(--muted); }
"""


def _panel_document(title: str, heading: str, subtitle: str, body: str) -> str:
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        f"<style>\n{_PANEL_STYLE}\n</style>\n"
        "</head>\n"
        "<body>\n"
        "<main>\n"
        f"  <h1>{html.escape(heading)}</h1>\n"
        f'  <p class="sub">{html.escape(subtitle)}</p>\n'
        f"{body}\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def render_panel_html(panel: dict[str, Any]) -> str:
    """Render the divergence panel as standalone HTML (legacy API)."""
    return _panel_document(
        "Divergence Panel",
        "Divergence Panel",
        "Two books, kept apart. The system book is what the gates judge.",
        _panel_body(panel),
    )


def write_panel(
    trades: list[dict[str, Any]], path: str | Path, max_added_rate_pct: float
) -> Path:
    """Write the panel to `path` as one self-contained file (legacy API)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_panel_html(divergence_panel(trades, max_added_rate_pct)), encoding="utf-8"
    )
    return target


def write_signals_json(signals: dict[str, Any], path: str | Path) -> Path:
    """Write signals.json for Cloudflare Pages consumption."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(signals, indent=2), encoding="utf-8")
    return target


def write_page(
    page: dict[str, Any],
    path: str | Path,
    signals_json: dict[str, Any] | None = None,
    policy: dict[str, Any] | None = None,
) -> Path:
    """Write the market status page. One definition, both call shapes.

    The optional arguments let the daily job pass real signals and policy while
    older two-argument callers still render from the page dict.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if signals_json is None:
        signals_json = {
            "days": [{"date": page.get("date", ""), "updates": page.get("updates", [])}]
        }
    if policy is None:
        policy = {
            "capital": {"paper_capital_inr": 100000},
            "live": {"default_total_loss_rupee_cap": 30000},
        }
    target.write_text(render_flux_page(page, signals_json, policy), encoding="utf-8")
    return target