# Gap analysis: fno as a self-learning options research system

Date: 2026-12-04. Scope: the six Jira tasks KAN-139…144 (labelled `fno`) and the
code committed for them at `25c6fd2`. Paper trading only throughout.

**Update (owner chose "loop wiring first")**: G1, G2 and G3 are now wired at
`1937fd2` (Jira KAN-168, Done): `runner.py` binds a candidate to the shared
backtest engine, `cycle.py` runs evaluate → critique → monitor → learn with a
`cycle_id` on every log, and `learning.py` turns feedback into append-only child
strategies. The CLI works with a clearly-labelled fixture runner; the real runner
fails closed until the session archive and owner config exist. **This proves the
loop closes, not that it learns anything** — G4 (data, labels, frozen windows)
and G5/G9/G7 (promotion controls, config nulls, deeper validation) are still
open and must not be skipped before any candidate is believed.

## What happened

The six issues were treated as six **independent modules**. They have empty Jira
descriptions and no dependency links, and no written spec of the "steps" exists
in Jira, Confluence, the wiki, this repo, or the accessible session memories (the
mcp-hub tunnel was down). The order used was the one agreed in-session:
KAN-140 → 139 → 142 → 144 → 143 → 141.

That order built the *organs* of a research loop but not the *circulation*:

```
KAN-140  Strategy record        register_strategy()      ✓ append-only, fail-closed
KAN-139  Hypotheses              generate_candidates()    ✓ indicator combinations
KAN-142  Critique                detect_weakness()        ✓ sign-flip / no-edge
KAN-144  Experiments             run_experiments()        ✓ injectable runner
KAN-143  Monitor                 monitor_once()           ✓ closed-set feedback
KAN-141  Gate                    validate_before_deployment() ✓ paper-only gate
```

**A self-learning system needs a closed loop, and none of these functions call
the next one in production.** Verified: `run_registered` and `monitor_once` have
no caller outside tests; `feedback_signals` output is written to
`data/experiments/feedback.jsonl` and never read again; `Strategy.status` is
never updated after registration; `parent_id` is never used to create a child.

Target loop this must become:

```
hypothesise → evaluate (real engine, frozen windows) → critique → learn
     ↑                                                     │
     └──────── monitor paper book ── gate ──────────────────┘
```

## Gaps, ordered by severity

**P0 — blocks the loop entirely**

| # | Gap | Evidence | Resolution |
|---|---|---|---|
| G1 | No orchestrator or CLI runs one cycle end-to-end | no production caller of `run_registered` (`experiments.py:74`) or `monitor_once` (`monitor.py:83`) | `src/fno/research.py` with `run_cycle()` + `scripts/run_research_cycle.py`; one offline cycle test proving a full turn |
| G2 | Generated candidates are not executable | `ideas.generate_candidates` (`ideas.py:50`) emits indicator names + `parameters={}`; `backtest.run_backtest` (`backtest.py:191`) takes `conditions`, `risk_inr`, `stop_pct`, `target_inr` — no strategy argument | an executable strategy spec (entry rule, contract selector, horizon, cost assumptions) plus a `runner(strategy) -> metrics` adapter that calls the existing engine; no new indicator maths (AGENTS.md rule 5) |
| G3 | Feedback does not change the next hypothesis | `monitor.feedback_signals` (`monitor.py:46`) writes signals; nothing reads them; `strategy.STATUSES` (`strategy.py:34`) is never moved | `apply_feedback(signals)` creates **new** child `Strategy` rows (new id, `parent_id`, new status) — append-only, never in-place; `investigate_data` blocks generation; `drop_candidate` records a rejected child |
| G4 | No honest ground truth to learn from | `data/paper/book.jsonl` has 4 `NO_TRADE` rows, `config_version=phase2-starter-v1`; FO archive ends 2024-07-05 with an ~80-session hole and ~500 uncollected Fyers sessions; `tests/test_labels.py:16-20` is `pass` | finish the Fyers backfill (owner's daily token), implement + test `labels.build_labels`, freeze train / validation / **untouched confirmation** windows before any search |
| G5 | No protection against fitting the search itself | combinatorial search produces 55 size-2 candidates; the backtest test window is already burned; `backtest.random_baseline` (`backtest.py:702`) exists but is never used in promotion; `validate_before_deployment` (`validation.py:43`) only checks counts and syntax | pre-declare promotion criteria: random-entry control, walk-forward over splits, multiplicity correction for N candidates, regime coverage, and `books.evaluate_config_segmentation` — all before generating candidates |

**P1 — makes the loop shallow or unsafe**

| # | Gap | Evidence | Resolution |
|---|---|---|---|
| G6 | Sensitivity perturbs metadata that never reaches the engine | `ideas` produces empty `parameters`; `sensitivity.variants` (`sensitivity.py:25`) multiplies them; int windows become floats (`10 → 5.0`) | bind parameters to real backtest config keys, preserve int types, evaluate each variant through the same runner as the baseline |
| G7 | Validation gate does not test the trading gates | `validation.py:43-70` checks evidence counts, `validate_policy` and syntax only — not expectancy, drawdown, daily stop, regimes, calibration or rule violations | call `guardrails.evaluate_paper_from_books` with real run facts; keep the compile check; fail closed with reasons |
| G8 | No declared learning objective | no metric defines "the loop improved" anywhere | pre-declare: out-of-sample net expectancy, Brier score, stability under perturbation, failed-run rate; store in config with `null` where the owner has not decided |
| G9 | Research controls are literals or absent | `FACTORS=(0.5,2.0)` (`sensitivity.py:19`), `max_size=2`, `HORIZONS=(1,3,5)`; `config/policy.toml` has no research section and no `null`/`TODO(owner)` fields | add `config/research.toml`: perturbation factors, candidate budget, search depth, confirmation window, multiplicity method — owner-defined fields stay `null` and block the cycle |
| G10 | Shipped path cannot execute a cycle | `scripts/daily_job.py` calls undefined `_telegram_send` and uses `metrics` before assignment; `panel.write_page` is shadowed by a later 4-arg def; `scripts/run_intraday.py:155` SyntaxError (already reported by `validation.check_syntax`) | repair as a dedicated task before wiring the orchestrator; do not hide it in the loop |
| G11 | Phase 4 model line is outside the loop | `gonogo.evaluate_go_no_go` (`gonogo.py:82`), `models.LogisticBaseline` have no caller from experiments; label builder is a stub | run label builder → baseline → go/no-go as one candidate evaluation; models stay in shadow mode until promotion criteria are met |

**P2 — auditability**

| # | Gap | Evidence | Resolution |
|---|---|---|---|
| G12 | Logs cannot be joined into one experiment | four append-only JSONL files with no shared cycle/run id | a `cycle_id` on every row in registry, runs, weakness and feedback |
| G13 | Tests prove plumbing, not learning | 361 unit tests pass; zero end-to-end cycle test; zero test that a weak candidate is replaced next cycle | one offline cycle test with a fake runner and fixture archive proving feedback produces a different child candidate |

## What is already right and must be preserved

- Append-only everywhere (`strategy.py`, `sensitivity.py`, `experiments.py`, `monitor.py`); corrections are new rows.
- Fail-closed validation: missing metadata, unknown parent, missing policy/book, malformed rows and bad factors all produce reasons, never a silent pass.
- The single decision path (`features.compute` → `gates` → `contract` → `ledger`) is untouched; the new modules do not reimplement it.
- No order, execute, live-trading or deploy code was added. The validation gate only answers "may we proceed".

## Resolution order (smallest first that unblocks the next)

1. **G10** — repair the shipped path so a cycle can actually run (compile + smoke).
2. **G4** — data + labels + frozen windows; without this, every "learning" number is fitting the burned archive.
3. **G2 + G1** — executable candidate spec, real runner adapter, `run_cycle()` CLI, end-to-end test.
4. **G5 + G9 + G7** — pre-declared promotion gate with random control and multiplicity; research config with owner `null`s.
5. **G3 + G12** — feedback creates child candidates; `cycle_id` joins all logs.
6. **G11** — labels → baseline → go/no-go; shadow mode only.

No live trading or order path is part of any step. Thresholds stay in config
until the owner sets them; a `null` blocks the cycle with a reason.

## Promotion gates — 2026-12-06

G5 is now wired: `fno/promotion.py` requires a random-entry control, the policy
expectancy floor and a Bonferroni-corrected p-value before a candidate is
promoted; `config/research.toml` holds the method parameters. `cycle.run_cycle`
calls it for every evaluated candidate and records blocked reasons, and
`validate_before_deployment(promotion_results=...)` refuses a deployment whose
candidate was not promoted. A missing control or p-value is always a blocking
reason, never a pass. This is a statistical gate, not a licence to trade —
the owner's entry conditions in `config/conditions.toml` are still unset.

## Open question for the owner

The "steps" said to have been clarified are not present in any accessible
system. This analysis infers the loop from the six task titles and the repo's
`plans/fno/signals-plan.md`. The exact clarification must be supplied or
confirmed before stage 3 is implemented.
