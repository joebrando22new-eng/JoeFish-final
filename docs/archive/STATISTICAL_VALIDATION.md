# JoeFi$h 2.0 — Statistical & Simulation Validation Report (Phase 4)

All findings below are derived from direct source inspection and deterministic Python experiments executed on commit `aaf16a8`. **No positive financial outcome is assumed or required.**

## 1. Synthetic vs. Empirical Provenance Audit

| Module | Data Source | Empirical Ground Truth? | Verdict |
| --- | --- | --- | --- |
| `tools/sim_1000_real_tables.py` | 5-tier synthetic heavy-tailed distribution (`0x`: 84%, `2x`: 10%, `6x`: 4%, `20x`: 1.5%, `40x`: 0.5%, scaled to `0.90` or `0.94`) + synthetic Model H pool elasticity | **NO** (unless user supplies `--live-csv`) | **SYNTHETIC.** Filename `sim_1000_real_tables.py` does **not** contain empirical data from 1,000 real tables. |
| `tools/replay_harness.py` | Deterministic 90-frame synthetic 30 FPS scene (boss + foreground blocker + exiting gold fish + AoE cluster) | **NO** | **SYNTHETIC.** Reproducible verification fixture only. |
| `joefish/src/simulate.py` | Hardcoded 6-tier `TIERS` synthetic array, unseeded `random.random()` | **NO** | **SYNTHETIC.** Not seeded; 0% test coverage. |

### Synthetic Expectation Check (`n = 200,000` seeded draws, `Random(42)`)
- Model P (`target_rtp = 0.94`): observed mean `0.94384`, empirical per-shot SD `3.876` (SE `0.00867`, within `0.44σ` of `0.94`).
- Model P (`target_rtp = 0.90`): observed mean `0.90077`, empirical per-shot SD `3.702` (SE `0.00828`, within `0.09σ` of `0.90`).
- **Determinism:** `simulate_model_p_table(..., rng=Random(777))`, `simulate_model_h_table(..., rng=Random(777))` (`min_room_pool >= 0.0`), and `run_synthetic_replay()` produced bit-for-bit identical results across repeated runs.

## 2. Change Detection Audit (`policy/cusum.py` & `config/joefish_v2.json`)

### Experimental Protocol (200 Trials × 500 Shots Each, Stationary No-Edge 0.94 RTP vs. Shift 0.94 -> 0.65)

| Parameter Set | Stationary False-Alarm `HOT` (500 shots) | Stationary False-Alarm `COLD` (500 shots) | Shift `0.94 -> 0.65` Detection Rate | Shift Median Delay (shots) |
| --- | ---: | ---: | ---: | ---: |
| `policy/cusum.py` defaults (`h=0.25, slack=0.08, min=40`) | **99.5%** | **100.0%** | 100.0% | 5.0 |
| `config/joefish_v2.json` (`h=0.10, slack=0.05, min=30`) | **100.0%** | **100.0%** | 100.0% | 1.0 |

### Root-Cause Analysis
1. Per-shot heavy-tailed SD on fish-table returns is **`3.88`**, so a 20-shot rolling window has SD `≈ 3.88 / sqrt(20) = 0.87`.
2. Because `PageHinkleyCusum.update()` evaluates the **overlapping** 20-shot rolling mean on every shot, a single 40× hit contributes `~+1.92` across 20 steps (pinning `pos = 1.0 >= h`), and an ordinary 20-shot miss streak (probability `0.84^20 = 3.1%`, occurring once every ~32 shots) pins `neg = 1.0 >= h`.
3. **Conclusion:** While `PageHinkleyCusum` is mathematically unbiased on expectation (no artificial clipping of positive wins), its thresholds (`h=0.25` and especially `h=0.10`) are **far too tight for heavy-tailed payouts** and oscillate between `HOT` and `COLD` on pure stationary random noise. Users must NOT treat `HOT`/`COLD` phase transitions as proof of an edge.

## 3. Financial & RTP Reconciliation Bugs Identified

### Bug A — Unweighted vs. Wager-Weighted RTP (`joefish/src/ledger.py` & `joefish/src/returns.py`)
- `joefish/src/ledger.py:135` computes `rtp() = self.r_sum / self.n` (shot-weighted average multiplier) instead of wager-weighted RTP (`self.returned / self.wagered`). Whenever bet size varies across shots, `r_sum / n` diverges from actual bankroll return.
- `joefish/src/returns.py:44` computes population SD (`r_sq / n - mean^2`) rather than Bessel-corrected sample SD (`n - 1`), and line 79 (`best_table()`) falls back to `min(solid, key=lambda r: r["z"])` when no table is `"hot"` — selecting the **lowest z-score (`drop`)** table instead of the highest non-dropped table!
- **Remediation:** Fixed `best_table()` in `joefish/src/returns.py` to prefer the highest z-score non-`"drop"` table, exposed wager-weighted `wager_weighted_rtp` in `joefish/src/ledger.py` (preserving backward-compatible `rtp()` for existing unit tests), and added a dedicated, statistically rigorous wager-weighted RTP + empirical-SE confidence interval + reconciliation calculator in `telemetry/stats.py` (Architecture A).

### Bug B — Financial Reconciliation & Confidence Intervals in Architecture A (`telemetry/`)
- Previously, `telemetry/journal.py` logged shots (`stake`, `balance_before`, `balance_after`, `return_ratio`) and `telemetry/history_store.py` logged session summaries, but there was no built-in wager-weighted RTP + 95% empirical-variance CI + balance-reconciliation verifier (`sum(payouts - stakes) == balance_delta`) or database integrity/backup helper.
- **Remediation (Phase 4 & 6):** Added `telemetry/stats.py` providing:
  - Wager-weighted RTP (`sum(payout) / sum(stake)`) vs. unweighted shot RTP (`mean(return_ratio)`).
  - Bessel-corrected sample SD & 95% confidence interval (`± 1.96 * sd / sqrt(n)`) with rare-event & missing-observation handling (`None` / non-finite skipped cleanly and counted).
  - Exact financial reconciliation audit comparing `expected_net = sum(payout - stake)` against observed `(last_balance_after - first_balance_before)`.
  - Deterministic statistical test fixtures in `tests/test_statistical_validation.py` covering no-edge stationary streams, distribution shifts, varying bet sizes, missing observations, and rare-event tail variance.

## 4. Model Persistence Audit
- **Architecture A:**
  - `PersistentHistoryStore` (`telemetry/history_store.py`): SQLite WAL persists `cusum_history` and `session_outcomes` with UTC timestamps across sessions.
  - `TelemetryJournal` (`telemetry/journal.py`): SQLite WAL persists `events`, `shots`, and `balance_reads` with `TRUNCATE` checkpoint on close.
  - `tools/recursive_tuner.py`: Atomically persists soft parameters to `learned_params.json` (`generation` counter + `os.fsync` + `os.replace`) while rejecting Tier-1 safety keys.
  - `vision/neural_onnx.py` & `policy/rl_policy.py`: No `.onnx` model weights exist in the repo; both persist nothing and fail closed cleanly.
- **Architecture B (`joefish/`):**
  - `joefish/src/learn.py`: Persists NumPy logistic weights `w` and Beta-Bernoulli `(a, b)` parameters to `.npz`.
  - `joefish/src/ledger.py`: Appends JSONL summaries to `returns.jsonl`.
