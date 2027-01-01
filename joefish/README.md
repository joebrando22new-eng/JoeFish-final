# JoeFi$h
Pixel-level agent for canvas fish tables. Screen in, synthetic pointer events out.

## Quick Install
- **Windows (one-click)**: Double-click `Install_JoeFish.bat` (installs `.venv`, dependencies, Tesseract OCR, Playwright Chromium, and Desktop/Start Menu shortcuts).
  - Build standalone `.exe`: `Install_JoeFish.bat -BuildExe`
  - Build full Setup wizard (`JoeFish-Setup-x64.exe`): `Install_JoeFish.bat -BuildSetup`
- **Linux / macOS**: `./install.sh` (pass `--build-bin` to compile a standalone binary).
- **Manual**:
  `pip install -r requirements.txt && playwright install chromium`
  install the Tesseract binary
  `python app.py`

First run: select a table profile in Calibrate, supply the starting balance anchor (`--anchor <amount>` or via panel Start), confirm dry-run arming on observed delta, then run live (`status: live`). CLI supports `--slug`, `--dry`, `--anchor`, and `--allow-unprofiled`.
Hotkeys: `F8` panic (releases mouse before stopping), `F9` pause, `F10` dry toggle.
No profit is guaranteed.

## Configuration Keys

Every leaf key in `config.yaml` and `src/config_valid.py` (`DEFAULTS`):

| Key | Default | Type / Range | Effect |
| --- | --- | --- | --- |
| `url` | `"https://dragonfury.club"` | `str` (non-empty) | Target URL opened by the browser adapter. |
| `profile_dir` | `"./chrome-profile"` | `str` (non-empty) | Persistent Chromium user-data directory for browser sessions. |
| `cdp_url` | `""` | `str` | CDP endpoint of an already-running Chrome to hook (e.g. `http://127.0.0.1:9222`). Empty = auto-probe common ports. |
| `auto_hook` | `true` | `bool` | On start, try to hook an existing Chrome debug session before launching a new browser. Falls back to launch when no debug session is found. |
| `window_title` | `""` | `str` | Window adapter: case-insensitive substring of the target desktop window title to hook. |
| `adapter` | `"browser"` | `"browser" \| "window" \| "adb"` | Capture and synthetic input backend adapter. |
| `viewport` | `[1366, 768]` | `[int > 0, int > 0]` | Logical browser viewport width and height in pixels. |
| `fps` | `30` | `int` (`1..240`) | Target capture/control loop frame rate. |
| `wager_up_key` | `"+"` | `str` (non-empty) | Synthetic key tapped to step stake up one ladder rung. |
| `wager_down_key` | `"-"` | `str` (non-empty) | Synthetic key tapped to step stake down one ladder rung. |
| `bullet_speed_px_s` | `2200` | `float > 0` | Nominal projectile speed in logical pixels/sec for lead prediction. |
| `still_px` | `6` | `float >= 0` | Spatial deadband below which cursor jitter is suppressed. |
| `hysteresis` | `0.18` | `float` (`0.0..1.0`) | Relative score advantage required to switch locked targets. |
| `reaction_ms` | `90` | `float >= 0` | Minimum human-like reaction delay in milliseconds. |
| `stale_ms` | `500` | `float > 0` | Maximum frame capture age (ms) before firing pauses safely. |
| `shot_hold_s` | `0.08` | `float` (`0 < x <= 0.5`) | Bounded press duration per shot (seconds); the button is always released after this hold. |
| `tremor.sigma_px` | `1.4` | `float >= 0` | Gaussian micro-tremor standard deviation in logical pixels. |
| `tremor.saccade_p` | `0.05` | `float` (`0.0..1.0`) | Per-tick probability of a subtle cursor saccade perturbation. |
| `budget.max_level` | `10` | `int >= 1` | Maximum selectable wager ladder rung index. |
| `budget.refill_shots` | `30` | `int >= 1` | Shot reserve multiplier when sizing affordable stakes. |
| `budget.floor_frac` | `0.35` | `float` (`0.0..ceiling_frac`) | Minimum session bankroll fraction floor before halting/stepping down. |
| `budget.ceiling_frac` | `1.0` | `float` (`0.0 < x <= 1.0`) | Upper fraction of balance eligible for budget allocation. |
| `goal.target` | `1000` | `float > 0` | Profit/balance halt target for the session policy. |
| `goal.fraction` | `0.07` | `float` (`0.0 < x <= 1.0`) | Fraction of bankroll allocated to per-shot stake selection (`budget.wager`). |
| `goal.ratchet` | `0.30` | `float` (`0.0..1.0`) | Fraction of peak session gains locked in as trailing profit floor. |
| `goal.deposit` | `20` | `float >= 0` | Nominal per-attempt deposit benchmark. |
| `goal.max_attempts` | `25` | `int >= 1` | Maximum automated attempts before campaign stop. |
| `goal.max_spend` | `500` | `float >= 0` | Total campaign spend ceiling across attempts. |
| `goal.cooldown_s` | `45` | `float >= 0` | Wait interval in seconds between consecutive attempts. |
| `goal.auto_switch` | `false` | `bool` | Whether the multi-attempt runner rotates profiles automatically. |
| `jackpot.chase_ratio` | `2.0` | `float > 0` | Progressive meter multiplier above baseline that enables jackpot boost. |
| `jackpot.grand_ratio` | `0.8` | `float > 0` | Threshold ratio relative to Grand pot baseline for jackpot prioritization. |
| `start_balance` | `20` | `float >= 0` | Fallback starting balance benchmark for session spend/gain accounting. |
| `ev_floor` | `0.8` | `float` (`0.0 < x <= 10.0`) | Minimum expected value required by `Duty` before firing (`duty` gate). |
| `min_gap_ms` | `90` | `float >= 0` | Minimum inter-shot interval in milliseconds enforced by `Duty`. |
| `max_per_sec` | `8` | `int` (`1..100`) | Hard rolling 1-second shot-rate ceiling enforced by `Duty`. |
| `latency_budget_ms` | `150` | `float >= 0` | End-to-end capture/actuation latency budget added to `burst_ms` for contention lifetime gate. |
| `burst_ms` | `250` | `float >= 0` | Firing burst window added to `latency_budget_ms` for `Contention.lifetime_ms`. |
| `freshness_ms` | `1500` | `float > 0` | Maximum age (ms) of the last `Confirmed` HUD balance read allowed by `Exam` (`exam` gate). |
| `wager_cap_frac` | `0.20` | `float` (`0.01..2.0`) | Max rolling recent wager as fraction of balance (`recent_wager + next_wager <= wager_cap_frac * balance`). |
| `allow_unprofiled` | `false` | `bool` | Allow shadow/dry observation (never live arming) on `status: unprofiled` tables. |
| `auto_field` | `false` | `bool` | Pre-flight OCR check of the balance rect with negative controls; on refusal the bundled geometry is retained. |
| `self_tune` | `false` | `bool` | 1+1 evolution over `ev_floor`, `min_gap_ms`, `max_per_sec`, `hysteresis`, `still_px`, scored on windowed wager-weighted RTP. |
| `capture.mode` | `""` | `str` (`""`, `browser`, `window`, `adb`, `cdp`) | Capture backend override; empty follows `adapter`. |
| `capture.rect` | `null` | `null` or `[x,y,w,h]` int | Capture crop in window/client pixels; `null` = full frame. |
| `capture.ref` | `[768, 1024]` | `[w,h]` int >= 64 | Normalized reference frame for coords/calibration. |
| `capture.normalize` | `true` | `bool` | Resize cropped frame to `capture.ref`. |
| `cdp.port` | `9222` | `int` (`1..65535`) | Chrome DevTools port for CDP hook/probe. |
| `cdp.url_match` | `""` | `str` | Optional URL/title substring to select the target tab. |
| `cdp.timeout` | `3.0` | `float` (`0.2..30.0`) | CDP connect/probe timeout seconds. |
| `config_version` | `1` | `int >= 1` | Config schema version; older configs are stamped/migrated by defaults loader. |

## Environment Variables

Copy `.env.example` to `.env` to override runtime paths, panel binding, or optional LLM credentials:

| Variable | Default | Effect |
| --- | --- | --- |
| `JOEFISH_HOST` | `127.0.0.1` | Host interface bound by the FastAPI web panel in `app.py`. |
| `JOEFISH_PORT` | `0` | TCP port for `app.py` (`0` selects an ephemeral free localhost port). |
| `JOEFISH_DATA_DIR` | `""` | Override writable directory for `config.yaml`, `profiles/`, models, habits, and logs. |
| `TESSERACT_CMD` | `""` | Explicit path to `tesseract` executable (checked before `PATH` and standard install paths). |
| `PLAYWRIGHT_BROWSERS_PATH` | `""` | Override Playwright Chromium cache directory (defaults to persistent `ms-playwright` cache, bypassing frozen `_MEI` temp folders). |
| `VENICE_API_KEY` | `""` | Optional Venice AI API key enabling `Brain` and `Coach` vision advisors. |
| `VENICE_MODEL` | `""` | Optional Venice AI model identifier paired with `VENICE_API_KEY`. |
