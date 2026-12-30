#!/usr/bin/env python3
"""Build VibeOne's pure static PWA distribution directory."""

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibeone.relay_branding import apply_relay_branding  # noqa: E402
from vibeone.web_build import build_web_dist  # noqa: E402


def _resolve_relay_web_dist() -> Path:
    env_dir = os.environ.get("VIBEONE_RELAY_WEB_DIST", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return ROOT.parent / "vibeone-relay" / "web_dist"


def _verify_dist(dist_dir: Path) -> None:
    required = [
        dist_dir / "index.html",
        dist_dir / "sw.js",
        dist_dir / "static" / "app.bundle.js",
        dist_dir / "static" / "app.css",
    ]
    for path in required:
        if not path.is_file() or path.stat().st_size <= 0:
            raise RuntimeError(f"Incomplete web_dist artifact: missing or empty {path}")
    html = (dist_dir / "index.html").read_text(encoding="utf-8")
    if "app.bundle.js" not in html or "app.css" not in html:
        raise RuntimeError(f"Invalid index.html in {dist_dir}: missing bundle/css references")


def _sync_dir(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    stamp = f"{os.getpid()}-{int(time.time() * 1000)}"
    staging = dst.parent / f".{dst.name}.staging-{stamp}"
    backup = dst.parent / f".{dst.name}.backup-{stamp}"
    try:
        shutil.copytree(src, staging)
        if (staging / "manifest.json").is_file() or (staging / "build-meta.json").is_file():
            apply_relay_branding(staging)
        _verify_dist(staging)
        if dst.exists():
            os.rename(dst, backup)
        try:
            os.rename(staging, dst)
        except Exception:
            if backup.exists() and not dst.exists():
                os.rename(backup, dst)
            raise
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build self-contained VibeOne static PWA assets.",
    )
    parser.add_argument(
        "--out",
        default=str(ROOT / "web_dist"),
        help="Output directory for static PWA assets (default: ./web_dist)",
    )
    parser.add_argument(
        "--no-sync-relay",
        action="store_true",
        help="Skip auto-syncing built assets to sibling vibeone-relay/web_dist",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print build metadata as JSON",
    )
    args = parser.parse_args()

    out_dir = Path(args.out).expanduser()
    meta = build_web_dist(ROOT, out_dir)
    synced_relay = ""
    if not args.no_sync_relay and out_dir.resolve() == (ROOT / "web_dist").resolve():
        relay_dist = _resolve_relay_web_dist()
        if relay_dist.parent.exists() and relay_dist.resolve() != out_dir.resolve():
            _sync_dir(out_dir, relay_dist)
            synced_relay = str(relay_dist.resolve())
            meta["synced_relay_web_dist"] = synced_relay

    if args.json:
        print(json.dumps(meta, ensure_ascii=False))
    else:
        print(
            f"Built VibeOne static web assets -> {out_dir.resolve()} "
            f"(bundle={meta['bundle_v']}, css={meta['app_css_v']}, scripts={len(meta['app_scripts'])})"
        )
        if synced_relay:
            print(f"Synced static web assets -> {synced_relay}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
