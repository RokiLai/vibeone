"""Static assets, PWA files, index template assembly, and health check routes."""

import hashlib
import os
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse, HTMLResponse

from .. import config
from ..web_build import (
    VENDOR_MEDIA_TYPES,
    build_app_js_bundle_bytes,
    load_app_script_files,
    render_index_html_from_source,
)

_VENDOR_MEDIA_TYPES = dict(VENDOR_MEDIA_TYPES)
_APP_SCRIPT_FILES = load_app_script_files(config.BASE_DIR)

_STATIC_MEDIA_TYPES = {
    "app.css": "text/css; charset=utf-8",
    **{name: "application/javascript; charset=utf-8" for name in _APP_SCRIPT_FILES},
}

_BUNDLE_CACHE: Dict[str, Any] = {"sig": None, "bytes": b"", "hash": ""}
_FILE_HASH_CACHE: Dict[str, Tuple[Tuple[int, int], str]] = {}


def _resolve_web_dist_dir() -> Optional[Path]:
    raw = os.environ.get("VIBEONE_WEB_DIST_DIR", "").strip()
    if not raw:
        return None
    dist_dir = Path(raw).expanduser().resolve()
    if (dist_dir / "index.html").is_file():
        return dist_dir
    return None


def _file_version_hash(path: Path) -> str:
    try:
        st = path.stat()
    except OSError:
        return ""
    sig = (st.st_mtime_ns, st.st_size)
    key = str(path)
    cached = _FILE_HASH_CACHE.get(key)
    if cached and cached[0] == sig:
        return cached[1]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    _FILE_HASH_CACHE[key] = (sig, digest)
    return digest


def get_app_js_bundle() -> Tuple[bytes, str]:
    dist_dir = _resolve_web_dist_dir()
    if dist_dir is not None:
        dist_bundle = dist_dir / "static" / "app.bundle.js"
        if dist_bundle.is_file():
            raw = dist_bundle.read_bytes()
            return raw, _file_version_hash(dist_bundle)

    static_dir = config.BASE_DIR / "static"
    paths = [static_dir / name for name in _APP_SCRIPT_FILES]
    sig = tuple((p.stat().st_mtime_ns, p.stat().st_size) for p in paths)
    if _BUNDLE_CACHE["sig"] == sig and _BUNDLE_CACHE["bytes"]:
        return _BUNDLE_CACHE["bytes"], _BUNDLE_CACHE["hash"]

    raw, digest = build_app_js_bundle_bytes(config.BASE_DIR, _APP_SCRIPT_FILES)
    _BUNDLE_CACHE["sig"] = sig
    _BUNDLE_CACHE["bytes"] = raw
    _BUNDLE_CACHE["hash"] = digest
    return raw, digest


def render_index_html() -> str:
    dist_dir = _resolve_web_dist_dir()
    if dist_dir is not None:
        return (dist_dir / "index.html").read_text(encoding="utf-8")

    _, bundle_v = get_app_js_bundle()
    app_css_v = _file_version_hash(config.BASE_DIR / "static" / "app.css")
    tw_css_v = _file_version_hash(config.BASE_DIR / "vendor" / "tailwind.min.css")
    return render_index_html_from_source(config.BASE_DIR, bundle_v, app_css_v, tw_css_v)


def _asset_path(dist_rel: str, src_rel: str) -> Path:
    dist_dir = _resolve_web_dist_dir()
    if dist_dir is not None:
        return dist_dir / dist_rel
    return config.BASE_DIR / src_rel


def build_static_assets_router(
    get_manager: Callable[[], Any],
) -> Tuple[APIRouter, Dict[str, Any]]:
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse)
    async def serve_index():
        return HTMLResponse(content=render_index_html(), headers={"Cache-Control": "no-cache"})

    @router.get("/sw.js")
    async def serve_service_worker():
        return FileResponse(
            _asset_path("sw.js", "sw.js"),
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    @router.get("/manifest.json")
    async def serve_manifest():
        return FileResponse(
            _asset_path("manifest.json", "manifest.json"),
            media_type="application/manifest+json",
        )

    @router.get("/apple-touch-icon.png")
    async def serve_apple_touch_icon():
        return FileResponse(
            _asset_path("apple-touch-icon.png", "icons/apple-touch-icon.png"),
            media_type="image/png",
        )

    @router.get("/icon-192.png")
    async def serve_icon_192():
        return FileResponse(
            _asset_path("icon-192.png", "icons/icon-192.png"),
            media_type="image/png",
        )

    @router.get("/icon-512.png")
    async def serve_icon_512():
        return FileResponse(
            _asset_path("icon-512.png", "icons/icon-512.png"),
            media_type="image/png",
        )

    @router.get("/favicon.png")
    @router.get("/favicon.ico")
    async def serve_favicon():
        return FileResponse(
            _asset_path("favicon.png", "icons/favicon.png"),
            media_type="image/png",
        )

    @router.get("/icon.svg")
    async def serve_icon():
        svg_path = _asset_path("icon.svg", "icons/icon.svg")
        if svg_path.is_file():
            return FileResponse(svg_path, media_type="image/svg+xml")
        return FileResponse(
            _asset_path("icon-512.png", "icons/icon-512.png"),
            media_type="image/png",
        )

    @router.get("/vendor/fonts/{filename}")
    async def serve_vendor_font(filename: str):
        if not filename.endswith(".woff2") or "/" in filename or "\\" in filename:
            raise HTTPException(status_code=404, detail="Vendor font not found")
        dist_dir = _resolve_web_dist_dir()
        fonts_root = ((dist_dir or config.BASE_DIR) / "vendor" / "fonts").resolve()
        path = (fonts_root / filename).resolve()
        if not path.is_file() or path.parent != fonts_root:
            raise HTTPException(status_code=404, detail="Vendor font not found")
        return FileResponse(
            path,
            media_type="font/woff2",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @router.get("/vendor/{filename}")
    async def serve_vendor_asset(filename: str, v: Optional[str] = None):
        media_type = _VENDOR_MEDIA_TYPES.get(filename)
        if not media_type:
            raise HTTPException(status_code=404, detail="Vendor asset not found")
        dist_dir = _resolve_web_dist_dir()
        vendor_root = ((dist_dir or config.BASE_DIR) / "vendor").resolve()
        path = (vendor_root / filename).resolve()
        if not path.is_file() or path.parent != vendor_root:
            raise HTTPException(status_code=404, detail="Vendor asset not found")
        cache_ctrl = (
            "public, max-age=31536000, immutable"
            if v and v == _file_version_hash(path)
            else "public, max-age=604800"
        )
        return FileResponse(
            path,
            media_type=media_type,
            headers={"Cache-Control": cache_ctrl},
        )

    @router.get("/static/app.bundle.js")
    async def serve_app_bundle(v: Optional[str] = None):
        raw, digest = get_app_js_bundle()
        cache_ctrl = (
            "public, max-age=31536000, immutable"
            if v and v == digest
            else "no-cache"
        )
        return Response(
            content=raw,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": cache_ctrl, "ETag": f'"{digest}"'},
        )

    @router.get("/static/{filename}")
    async def serve_static_asset(filename: str, v: Optional[str] = None):
        media_type = _STATIC_MEDIA_TYPES.get(filename)
        if not media_type:
            raise HTTPException(status_code=404, detail="Static asset not found")
        dist_dir = _resolve_web_dist_dir()
        static_root = ((dist_dir or config.BASE_DIR) / "static").resolve()
        path = (static_root / filename).resolve()
        if not path.is_file() or path.parent != static_root:
            raise HTTPException(status_code=404, detail="Static asset not found")
        cache_ctrl = (
            "public, max-age=31536000, immutable"
            if v and v == _file_version_hash(path)
            else "no-cache"
        )
        return FileResponse(
            path,
            media_type=media_type,
            headers={"Cache-Control": cache_ctrl},
        )

    @router.get("/api/health")
    async def health():
        return {"ok": True, "acp_connected": get_manager().connected}

    return router, {
        "serve_index": serve_index,
        "serve_service_worker": serve_service_worker,
        "serve_manifest": serve_manifest,
        "serve_apple_touch_icon": serve_apple_touch_icon,
        "serve_icon_192": serve_icon_192,
        "serve_icon_512": serve_icon_512,
        "serve_favicon": serve_favicon,
        "serve_icon": serve_icon,
        "serve_vendor_asset": serve_vendor_asset,
        "serve_app_bundle": serve_app_bundle,
        "serve_static_asset": serve_static_asset,
        "health": health,
    }
