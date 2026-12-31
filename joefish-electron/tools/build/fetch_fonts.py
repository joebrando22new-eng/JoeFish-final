#!/usr/bin/env python3
"""Download Google Fonts woff2 subsets into app/dist/fonts + write fonts.css.

Run once (network required); the downloaded files are committed in-tree so
builds/verifies thereafter are fully offline and deterministic.
"""
from __future__ import annotations

import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "app" / "dist" / "fonts"
CSS_URL = (
    "https://fonts.googleapis.com/css2?"
    "family=DM+Sans:ital,opsz,wght@0,9..40,400;0,9..40,500;0,9..40,600;0,9..40,700"
    "&family=JetBrains+Mono:wght@400;500;600;700"
    "&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap"
)
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    css = fetch(CSS_URL).decode("utf-8")
    urls = sorted(set(re.findall(r"url\((https://[^)]+\.woff2)\)", css)))
    if not urls:
        print("fetch_fonts: no woff2 urls found in CSS response")
        return 1
    total = 0
    for url in urls:
        name = url.rsplit("/", 1)[-1]
        data = fetch(url)
        (OUT / name).write_bytes(data)
        total += len(data)
        css = css.replace(url, f"/fonts/{name}")
    (OUT / "fonts.css").write_text(css, encoding="utf-8")
    print(f"fonts: {len(urls)} files, {total} bytes -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
