# Security

## Reporting

Open a private advisory on GitHub, or email the address in the repo profile.
Please do not open a public issue for a vulnerability.

## Supported versions

Only `main`. There are no backports.

## Runtime boundaries (active)

- **Electron main/preload (`joefish-electron/app/electron/`)**: renderer runs with `contextIsolation: true`, `nodeIntegration: false`, sandbox enabled. Preload exposes only the explicit `window.joefishDesktop` bridge (`preload.cjs`). IPC handlers are registered via the trusted-sender guard (`isTrustedAppSender` / app:// origin + main-frame checks).
- **Capture/picker**: `session.setDisplayMediaRequestHandler` validates trusted origin/frame (`isTrustedAppUrl`) before returning a source. Source selection is native main-process `desktopCapturer` + menu (no renderer-side picker HTML). Treat selected display/window contents as sensitive.
- **CDP/browser hook**: CDP is loopback-only (`127.0.0.1`) when used. `--remote-debugging-port` exposes local debug access while Chrome runs; do not expose it beyond localhost.
- **Local panel (`joefish/src/panel.py`)**: FastAPI panel is intended for loopback use; middleware rejects non-loopback clients. Optional `JF_PANEL_TOKEN` requires `X-JF-Token` for mutating requests.
- **Telemetry/logging**: no telemetry by default. Crash reporter is local (`uploadToServer: false`). Logs redact home paths where possible; do not log secrets.
- **Credentials**: `VENICE_API_KEY` / env secrets stay in `.env` (gitignored), never in repo.
- **Distribution/provenance**: installers/binaries are hash-pinned where configured (`joefish-electron/tools/bin/tool-hashes.json`). Release builds should publish SHA-256 checksums + commit SHA + build metadata; signing/SBOM is required before public trusted release.
