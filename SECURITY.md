# Security

## Reporting

Open a private advisory on GitHub, or email the address in the repo profile.
Please do not open a public issue for a vulnerability.

## Scope that matters

- Synthetic input and IPC: `joefish-electron/app/electron/` (`validation.cjs` is the sanitiser boundary).
- Credentials: `VENICE_API_KEY` lives in `.env`, never in the repo.
- Distribution: installers and `run.exe` are hash-pinned in `joefish-electron/tools/bin/tool-hashes.json`.

## Supported versions

Only `main`. There are no backports.
