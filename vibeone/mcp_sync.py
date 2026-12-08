"""Same-engine cross-account MCP configuration sync for AGY and Codex profiles."""

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from . import config

logger = config.logger

_BARE_TOML_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    try:
        tmp_path.write_text(text, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _read_agy_mcp_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(loaded, dict):
        return None
    servers = loaded.get("mcpServers")
    if servers is not None and not isinstance(servers, dict):
        return None
    return loaded


def _collect_sibling_agy_servers(home: Path, profiles_dir: Optional[Path]) -> Dict[str, Any]:
    if not profiles_dir or not profiles_dir.is_dir():
        return {}
    home_resolved = home.resolve()
    candidates: List[Tuple[float, str, Path]] = []
    try:
        entries = list(profiles_dir.iterdir())
    except OSError:
        return {}
    for cand in entries:
        if not cand.is_dir():
            continue
        try:
            if cand.resolve() == home_resolved:
                continue
        except OSError:
            continue
        cfg_file = cand / ".gemini" / "config" / "mcp_config.json"
        if not cfg_file.is_file():
            continue
        try:
            mtime = float(cfg_file.stat().st_mtime)
        except OSError:
            mtime = 0.0
        candidates.append((mtime, cand.name, cfg_file))

    candidates.sort(key=lambda item: (item[0], item[1]))
    merged: Dict[str, Any] = {}
    for _, _, cfg_file in candidates:
        data = _read_agy_mcp_json(cfg_file)
        if not data:
            continue
        servers = data.get("mcpServers") or {}
        for name, cfg in servers.items():
            if isinstance(name, str) and name and isinstance(cfg, dict):
                merged[name] = cfg
    return merged


def sync_shared_agy_mcp_config(
    home: Path,
    real_home: Path,
    profiles_dir: Optional[Path] = None,
) -> None:
    """Sync AGY `mcp_config.json` from REAL_HOME (or sibling AGY profiles) to `home`."""
    try:
        if home.resolve() == real_home.resolve():
            return
    except OSError:
        return

    primary = real_home / ".gemini" / "config" / "mcp_config.json"
    dst = home / ".gemini" / "config" / "mcp_config.json"

    if primary.is_file():
        if dst.is_symlink():
            try:
                if dst.resolve() == primary.resolve():
                    return
            except OSError:
                pass
            if not dst.exists():
                try:
                    dst.unlink()
                except OSError:
                    return
            else:
                return

        if not dst.exists() and not dst.is_symlink():
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.symlink_to(primary)
            except OSError as exc:
                logger.warning("Failed symlinking AGY mcp_config.json to %s: %s", dst, exc)
            return

        src_data = _read_agy_mcp_json(primary)
        dst_data = _read_agy_mcp_json(dst)
        if src_data is None or dst_data is None:
            return
        src_servers = src_data.get("mcpServers") or {}
        existing_servers = dst_data.get("mcpServers") or {}
        merged_servers = dict(existing_servers)
        for name, cfg in src_servers.items():
            merged_servers[name] = cfg
        if merged_servers != existing_servers:
            updated = dict(dst_data)
            updated["mcpServers"] = merged_servers
            try:
                _atomic_write_text(dst, json.dumps(updated, indent=2, ensure_ascii=False) + "\n")
            except OSError as exc:
                logger.warning("Failed merging AGY mcp_config.json into %s: %s", dst, exc)
        return

    sibling_servers = _collect_sibling_agy_servers(home, profiles_dir)
    if not sibling_servers:
        return
    if dst.is_symlink():
        if not dst.exists():
            try:
                dst.unlink()
            except OSError:
                return
        else:
            return

    dst_data = _read_agy_mcp_json(dst) if dst.is_file() else {"mcpServers": {}}
    if dst_data is None:
        return
    existing_servers = dst_data.get("mcpServers") or {}
    merged_servers = dict(existing_servers)
    for name, cfg in sibling_servers.items():
        if name not in merged_servers:
            merged_servers[name] = cfg
    if merged_servers != existing_servers or not dst.exists():
        updated = dict(dst_data)
        updated["mcpServers"] = merged_servers
        try:
            _atomic_write_text(dst, json.dumps(updated, indent=2, ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.warning("Failed syncing sibling AGY mcp_config.json into %s: %s", dst, exc)


def _advance_multiline_state(line: str, active_quote: Optional[str]) -> Optional[str]:
    """Track TOML multiline string delimiters (`\"\"\"` / `'''`) across lines."""
    i = 0
    n = len(line)
    while i < n:
        if active_quote == '"""':
            if line[i] == "\\":
                i += 2
                continue
            if line.startswith('"""', i):
                active_quote = None
                i += 3
                continue
            i += 1
        elif active_quote == "'''":
            if line.startswith("'''", i):
                active_quote = None
                i += 3
                continue
            i += 1
        else:
            ch = line[i]
            if ch == "#":
                break
            if line.startswith('"""', i):
                active_quote = '"""'
                i += 3
            elif line.startswith("'''", i):
                active_quote = "'''"
                i += 3
            elif ch == '"':
                i += 1
                while i < n:
                    if line[i] == "\\":
                        i += 2
                        continue
                    if line[i] == '"':
                        i += 1
                        break
                    i += 1
            elif ch == "'":
                i += 1
                while i < n:
                    if line[i] == "'":
                        i += 1
                        break
                    i += 1
            else:
                i += 1
    return active_quote


def _split_toml_table_keys(inner: str) -> Optional[Tuple[str, ...]]:
    segments: List[str] = []
    i = 0
    n = len(inner)
    while i < n:
        while i < n and inner[i].isspace():
            i += 1
        if i >= n:
            return None
        ch = inner[i]
        if ch == '"':
            i += 1
            buf: List[str] = []
            closed = False
            while i < n:
                if inner[i] == "\\":
                    if i + 1 >= n:
                        return None
                    buf.append(inner[i + 1])
                    i += 2
                    continue
                if inner[i] == '"':
                    closed = True
                    i += 1
                    break
                buf.append(inner[i])
                i += 1
            if not closed:
                return None
            segments.append("".join(buf))
        elif ch == "'":
            i += 1
            start = i
            end = inner.find("'", i)
            if end < 0:
                return None
            segments.append(inner[start:end])
            i = end + 1
        else:
            start = i
            while i < n and inner[i] not in (".", " ", "\t"):
                i += 1
            seg = inner[start:i]
            if not seg or not _BARE_TOML_KEY_RE.match(seg):
                return None
            segments.append(seg)

        while i < n and inner[i].isspace():
            i += 1
        if i >= n:
            break
        if inner[i] != ".":
            return None
        i += 1
        if i >= n:
            return None

    return tuple(segments) if segments else None


def _parse_toml_table_header(line: str) -> Optional[Tuple[str, ...]]:
    stripped = line.lstrip()
    if not stripped.startswith("[") or stripped.startswith("[["):
        return None
    i = 1
    n = len(stripped)
    quote: Optional[str] = None
    close_idx = -1
    while i < n:
        ch = stripped[i]
        if quote == '"':
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                quote = None
        elif quote == "'":
            if ch == "'":
                quote = None
        else:
            if ch == '"':
                quote = '"'
            elif ch == "'":
                quote = "'"
            elif ch == "]":
                close_idx = i
                break
        i += 1
    if close_idx < 0:
        return None
    trailing = stripped[close_idx + 1 :].strip()
    if trailing and not trailing.startswith("#"):
        return None
    return _split_toml_table_keys(stripped[1:close_idx])


def _split_toml_sections(text: str) -> List[Tuple[Optional[Tuple[str, ...]], List[str]]]:
    sections: List[Tuple[Optional[Tuple[str, ...]], List[str]]] = []
    cur_header: Optional[Tuple[str, ...]] = None
    cur_lines: List[str] = []
    active_quote: Optional[str] = None

    for line in (text or "").splitlines():
        if active_quote is None:
            hdr = _parse_toml_table_header(line)
            if hdr is not None:
                if cur_header is not None or cur_lines:
                    sections.append((cur_header, cur_lines))
                cur_header = hdr
                cur_lines = [line]
                active_quote = _advance_multiline_state(line, active_quote)
                continue
        cur_lines.append(line)
        active_quote = _advance_multiline_state(line, active_quote)

    if cur_header is not None or cur_lines:
        sections.append((cur_header, cur_lines))
    return sections


def _mcp_server_key(header: Optional[Tuple[str, ...]]) -> Optional[str]:
    if not header or header[0] != "mcp_servers":
        return None
    return header[1] if len(header) >= 2 else ""


def _trim_section_lines(lines: List[str], *, trim_leading: bool = False) -> List[str]:
    out = list(lines)
    if trim_leading:
        while out and not out[0].strip():
            out.pop(0)
    while out and not out[-1].strip():
        out.pop()
    return out


def merge_codex_mcp_toml(
    src_text: str,
    dst_text: str,
    *,
    overwrite_existing: bool = True,
) -> str:
    """Merge `[mcp_servers]` / `[mcp_servers.*]` sections from `src_text` into `dst_text`."""
    src_sections = _split_toml_sections(src_text)
    src_mcp: List[Tuple[Tuple[str, ...], List[str]]] = []
    for hdr, lines in src_sections:
        if hdr is not None and _mcp_server_key(hdr) is not None:
            trimmed = _trim_section_lines(lines)
            if trimmed:
                src_mcp.append((hdr, trimmed))
    if not src_mcp:
        return dst_text

    dst_sections = _split_toml_sections(dst_text)
    src_keys: Set[str] = {_mcp_server_key(h) or "" for h, _ in src_mcp}
    dst_existing_keys: Set[str] = {
        _mcp_server_key(h) or ""
        for h, _ in dst_sections
        if _mcp_server_key(h) is not None
    }

    if not overwrite_existing and src_keys.issubset(dst_existing_keys):
        return dst_text

    kept_sections: List[List[str]] = []
    dst_existing_by_key: Dict[str, List[Tuple[Tuple[str, ...], List[str]]]] = {}

    for idx, (hdr, lines) in enumerate(dst_sections):
        key = _mcp_server_key(hdr)
        trimmed = _trim_section_lines(lines, trim_leading=(idx == 0 and hdr is None))
        if not trimmed:
            continue
        if key is None:
            kept_sections.append(trimmed)
        elif overwrite_existing and key in src_keys:
            dst_existing_by_key.setdefault(key, []).append((hdr, trimmed))  # type: ignore[arg-type]
        else:
            kept_sections.append(trimmed)

    if overwrite_existing:
        src_norm_by_key: Dict[str, List[Tuple[Tuple[str, ...], List[str]]]] = {}
        for hdr, trimmed in src_mcp:
            k = _mcp_server_key(hdr) or ""
            src_norm_by_key.setdefault(k, []).append((hdr, trimmed))
        if src_keys.issubset(dst_existing_keys) and dst_existing_by_key == src_norm_by_key:
            return dst_text
        appended = [lines for _, lines in src_mcp]
    else:
        appended = [
            lines
            for hdr, lines in src_mcp
            if (_mcp_server_key(hdr) or "") not in dst_existing_keys
        ]
        if not appended:
            return dst_text

    all_blocks = kept_sections + appended
    if not all_blocks:
        return ""
    return "\n\n".join("\n".join(block) for block in all_blocks) + "\n"


def sync_shared_codex_mcp_config(
    codex_home: Path,
    real_home: Path,
    profiles_dir: Optional[Path] = None,
) -> None:
    """Sync Codex `[mcp_servers.*]` sections from REAL_HOME (or siblings) into `codex_home`."""
    default_home = real_home / ".codex"
    try:
        if codex_home.resolve() == default_home.resolve():
            return
    except OSError:
        return

    dst = codex_home / "config.toml"
    primary = default_home / "config.toml"

    try:
        dst_text = dst.read_text(encoding="utf-8") if dst.is_file() else ""
    except OSError:
        return

    if primary.is_file():
        try:
            src_text = primary.read_text(encoding="utf-8")
        except OSError:
            src_text = ""
        if any(_mcp_server_key(h) is not None for h, _ in _split_toml_sections(src_text)):
            merged = merge_codex_mcp_toml(src_text, dst_text, overwrite_existing=True)
            if merged != dst_text:
                try:
                    _atomic_write_text(dst, merged)
                except OSError as exc:
                    logger.warning("Failed syncing Codex MCP config into %s: %s", dst, exc)
            return

    if not profiles_dir or not profiles_dir.is_dir():
        return
    home_resolved = codex_home.resolve()
    candidates: List[Tuple[float, str, Path]] = []
    try:
        entries = list(profiles_dir.iterdir())
    except OSError:
        return
    for cand in entries:
        if not cand.is_dir():
            continue
        try:
            if cand.resolve() == home_resolved:
                continue
        except OSError:
            continue
        cfg_file = cand / "config.toml"
        if not cfg_file.is_file():
            continue
        try:
            mtime = float(cfg_file.stat().st_mtime)
        except OSError:
            mtime = 0.0
        candidates.append((mtime, cand.name, cfg_file))

    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    updated_text = dst_text
    for _, _, cfg_file in candidates:
        try:
            sib_text = cfg_file.read_text(encoding="utf-8")
        except OSError:
            continue
        updated_text = merge_codex_mcp_toml(sib_text, updated_text, overwrite_existing=False)

    if updated_text != dst_text:
        try:
            _atomic_write_text(dst, updated_text)
        except OSError as exc:
            logger.warning("Failed syncing sibling Codex MCP config into %s: %s", dst, exc)
