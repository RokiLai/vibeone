"""Pure static frontend builder for VibeOne PWA assets."""

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, Tuple

VENDOR_MEDIA_TYPES: Dict[str, str] = {
    "tailwind.min.css": "text/css; charset=utf-8",
    "tailwindcss.min.js": "application/javascript",
    "purify.min.js": "application/javascript",
    "marked.min.js": "application/javascript",
    "highlight.min.js": "application/javascript",
    "github-dark.min.css": "text/css",
    "katex.min.js": "application/javascript",
    "katex.min.css": "text/css; charset=utf-8",
    "jsQR.min.js": "application/javascript",
    "mermaid.min.js": "application/javascript",
}

_INCLUDE_RE = re.compile(r"<!--\s*INCLUDE:([A-Za-z0-9_.-]+\.html)\s*-->")

_ROOT_ICON_FILES: Tuple[Tuple[str, str], ...] = (
    ("apple-touch-icon.png", "apple-touch-icon.png"),
    ("icon-192.png", "icon-192.png"),
    ("icon-512.png", "icon-512.png"),
    ("favicon.png", "favicon.png"),
    ("favicon.png", "favicon.ico"),
)


def load_app_script_files(base_dir: Path) -> Tuple[str, ...]:
    manifest_path = base_dir / "static" / "manifest-scripts.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    scripts = data.get("app_scripts")
    if not isinstance(scripts, list) or not all(isinstance(s, str) and s for s in scripts):
        raise ValueError(f"Invalid app_scripts manifest: {manifest_path}")
    return tuple(scripts)


def sha256_short(raw: bytes, length: int = 12) -> str:
    return hashlib.sha256(raw).hexdigest()[:length]


def file_sha256_short(path: Path, length: int = 12) -> str:
    try:
        return sha256_short(path.read_bytes(), length=length)
    except OSError:
        return ""


def build_app_js_bundle_bytes(
    base_dir: Path,
    script_files: Tuple[str, ...] = (),
) -> Tuple[bytes, str]:
    scripts = script_files or load_app_script_files(base_dir)
    static_dir = base_dir / "static"
    parts = []
    for name in scripts:
        path = static_dir / name
        parts.append(f"/* === {name} === */\n")
        parts.append(path.read_text(encoding="utf-8"))
        parts.append("\n;\n")
    raw = "".join(parts).encode("utf-8")
    return raw, sha256_short(raw)


def render_index_html_from_source(
    base_dir: Path,
    bundle_v: str,
    app_css_v: str,
    tw_css_v: str,
) -> str:
    index_path = base_dir / "index.html"
    content = index_path.read_text(encoding="utf-8")
    templates_dir = (base_dir / "templates").resolve()

    def _replace(match: re.Match) -> str:
        name = match.group(1)
        part = (templates_dir / name).resolve()
        if part.parent != templates_dir or not part.is_file():
            return match.group(0)
        return part.read_text(encoding="utf-8")

    html = _INCLUDE_RE.sub(_replace, content)
    html = html.replace("__APP_BUNDLE_V__", bundle_v)
    html = html.replace("__APP_CSS_V__", app_css_v)
    html = html.replace("__TAILWIND_CSS_V__", tw_css_v)
    return html


def build_web_dist(base_dir: Path, out_dir: Path) -> Dict[str, Any]:
    """Assemble a self-contained static PWA directory ready for any static host or relay."""
    base_dir = base_dir.resolve()
    out_dir = out_dir.resolve()

    scripts = load_app_script_files(base_dir)
    bundle_bytes, bundle_v = build_app_js_bundle_bytes(base_dir, scripts)
    app_css_v = file_sha256_short(base_dir / "static" / "app.css")
    tw_css_v = file_sha256_short(base_dir / "vendor" / "tailwind.min.css")
    html = render_index_html_from_source(base_dir, bundle_v, app_css_v, tw_css_v)

    static_out = out_dir / "static"
    vendor_out = out_dir / "vendor"
    static_out.mkdir(parents=True, exist_ok=True)
    vendor_out.mkdir(parents=True, exist_ok=True)

    (out_dir / "index.html").write_text(html, encoding="utf-8")
    shutil.copy2(base_dir / "sw.js", out_dir / "sw.js")
    shutil.copy2(base_dir / "manifest.json", out_dir / "manifest.json")

    icons_dir = base_dir / "icons"
    for src_name, dst_name in _ROOT_ICON_FILES:
        src = icons_dir / src_name
        if src.is_file():
            shutil.copy2(src, out_dir / dst_name)

    svg_src = icons_dir / "icon.svg"
    if svg_src.is_file():
        shutil.copy2(svg_src, out_dir / "icon.svg")

    shutil.copy2(base_dir / "static" / "app.css", static_out / "app.css")
    (static_out / "app.bundle.js").write_bytes(bundle_bytes)
    for name in scripts:
        shutil.copy2(base_dir / "static" / name, static_out / name)

    for vendor_name in VENDOR_MEDIA_TYPES:
        src = base_dir / "vendor" / vendor_name
        if src.is_file():
            shutil.copy2(src, vendor_out / vendor_name)

    fonts_src = base_dir / "vendor" / "fonts"
    if fonts_src.is_dir():
        fonts_out = vendor_out / "fonts"
        fonts_out.mkdir(parents=True, exist_ok=True)
        for font_file in fonts_src.glob("*.woff2"):
            shutil.copy2(font_file, fonts_out / font_file.name)

    meta: Dict[str, Any] = {
        "bundle_v": bundle_v,
        "app_css_v": app_css_v,
        "tailwind_css_v": tw_css_v,
        "app_scripts": list(scripts),
    }
    (out_dir / "build-meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return meta
