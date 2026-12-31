# JoeFi$h 2.0 — Baseline Test Report (Phase 3)

**Base Commit:** `aaf16a8` (prior to Phase 6–8 consolidation changes)  
**Environment:** Linux Ubuntu 24.04 x86_64, Python 3.12.16, isolated virtual environments (`/tmp/venv-root`, `/tmp/venv-joefish`).

## 1. Architecture A — Root 9-Package Engine (`tests/`)

| Run Mode | Discovered | Passed | Failed | Skipped | Collection Errors | Duration | Coverage |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bare system Python (no `numpy`) | 30 | 0 | 0 | 0 | 9 (`ModuleNotFoundError: numpy`) | 3.56s | N/A |
| Isolated venv (uninstrumented) | 130 | **128** | **0** | **2** | 0 | 20.36s | N/A |
| Isolated venv (`--cov`, concurrent CPU load) | 130 | 127 | 1 (latency timing under `--cov`) | 2 | 0 | 72.67s | **81%** (6,213 stmts / 1,184 miss) |

### Skipped Tests (Honest Environment Skips)
1. `tests/test_golden_dragon_fkj.py:428` — `Real Golden Dragon screenshots are only present in the local calibration workspace`
2. `tests/test_golden_dragon_fkj.py:635` — `Real Golden Dragon screenshots are only present in the local calibration workspace`

### Coverage Highlights (Architecture A)
- `harness/types.py`: 99% | `telemetry/journal.py`: 99% | `safety/scene_guard.py`: 98% | `predict/targeting_math.py`: 97% | `predict/aoe_solver.py`: 96% | `policy/adaptive_controller.py`: 95% | `telemetry/history_store.py`: 94% | `policy/preplay_cusum.py`: 92% | `policy/cusum.py`: 90%.
- Lowest coverage (Windows-only / missing optional ONNX models): `vision/neural_onnx.py` (35%), `input/emit.py` (44%), `policy/rl_policy.py` (56%).

## 2. Architecture B — Nested Agent (`joefish/tests/`)

| Run Mode | Discovered | Passed | Failed | Skipped | Collection Errors | Duration | Coverage |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bare system Python (no `cv2`/`numpy`) | 19 errors | 0 | 0 | 0 | 19 | 3.86s | N/A |
| Isolated venv **without** system `tesseract` | 68 | 66 | 2 (`test_joefish.py` OCR assertions) | 0 | 0 | 31.99s | **67%** (3,280 stmts / 1,094 miss) |
| Isolated venv **with** `tesseract-ocr` 5.3.4 | 68 | **68** | **0** | **0** | 0 | 22.60s | 67% |

### Warnings Observed (Architecture B)
- `StarletteDeprecationWarning`: `httpx` deprecated in `starlette.testclient` (expects `httpx2` in future Starlette).
- `DeprecationWarning`: `@app.on_event("startup")` in `joefish/src/panel.py:58`.

## 3. Baseline Verdict
- Both pre-existing test suites are fundamentally healthy when executed in properly provisioned environments (128/128 non-skipped in Root, 68/68 in `joefish/`).
- No test assertions were disabled or weakened.
- Architecture A requires **zero external OS binaries**, whereas Architecture B requires system `tesseract-ocr` + Playwright Chromium.
