import json
import os
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from . import config

logger = config.logger

_quota_cache: Dict[str, Any] = {"ts": 0.0, "data": None}
_QUOTA_CACHE_TTL = 30.0
_AGY_USAGE_TIMEOUT = 30.0


def parse_quota_response(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Group models sharing the same quota pool (same remainingFraction + resetTime).

    Proto3 omits zero values, so a quotaInfo with resetTime but no remainingFraction means 0 remaining.
    """
    models = payload.get("models") or {}
    items = models.items() if isinstance(models, dict) else [(m.get("id", ""), m) for m in models if isinstance(m, dict)]
    groups: Dict[Tuple[float, str], Dict[str, Any]] = {}
    for mid, m in items:
        if not isinstance(m, dict):
            continue
        name = m.get("displayName")
        qi = m.get("quotaInfo")
        if not name or not isinstance(qi, dict):
            continue
        reset = str(qi.get("resetTime") or "")
        if "remainingFraction" in qi:
            frac = float(qi.get("remainingFraction") or 0.0)
        elif reset:
            frac = 0.0
        else:
            continue
        frac = max(0.0, min(1.0, frac))
        key = (round(frac, 6), reset)
        g = groups.setdefault(key, {"remaining": frac, "reset_time": reset, "models": []})
        if name not in g["models"]:
            g["models"].append(name)
    out = sorted(groups.values(), key=lambda g: (g["remaining"], g["reset_time"]))
    for g in out:
        g["models"].sort()
    return out


def parse_quota_summary(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Parse agy `/usage` JSON (`command.data` or direct `groups`) into 5h / weekly buckets."""
    data = payload
    if isinstance(payload.get("command"), dict) and isinstance(payload["command"].get("data"), dict):
        data = payload["command"]["data"]
    out: List[Dict[str, Any]] = []
    for g in data.get("groups") or []:
        if not isinstance(g, dict):
            continue
        desc = str(g.get("description") or "")
        members = []
        if ":" in desc:
            members = [x.strip() for x in desc.split(":", 1)[1].split(",") if x.strip()]
        buckets = []
        for b in g.get("buckets") or []:
            if not isinstance(b, dict):
                continue
            raw_rem = b.get("remaining_fraction") if "remaining_fraction" in b else b.get("remainingFraction")
            reset = str(b.get("reset_time") or b.get("resetTime") or "")
            if reset.startswith("1970-01-01"):
                reset = ""
            buckets.append(
                {
                    "window": str(b.get("window") or b.get("id") or b.get("bucketId") or ""),
                    "label": str(b.get("name") or b.get("displayName") or ""),
                    "remaining": max(0.0, min(1.0, float(raw_rem or 0.0))),
                    "reset_time": reset,
                }
            )
        order = {"5h": 0, "weekly": 1}
        buckets.sort(key=lambda b: order.get(b["window"], 9))
        out.append({"name": str(g.get("name") or g.get("displayName") or ""), "members": members, "buckets": buckets})
    return out


def _build_agy_cli_env(profile: str) -> Dict[str, str]:
    profile_home = config.ensure_profile_home(profile)
    env = os.environ.copy()
    env["HOME"] = str(profile_home)
    env["USER_REAL_HOME"] = str(config.REAL_HOME)
    token_file = config.get_profile_token_file(profile)
    if profile_home == config.REAL_HOME and not token_file.is_file():
        env.pop("AGY_CLI_FORCE_FILE_TOKEN_STORAGE", None)
    else:
        env.setdefault("AGY_CLI_FORCE_FILE_TOKEN_STORAGE", "1")
    return env


def _parse_cli_json_stdout(stdout: str) -> Dict[str, Any]:
    text = (stdout or "").strip()
    if not text:
        raise RuntimeError("agy /usage 未返回输出")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                return json.loads(line)
        raise RuntimeError("agy /usage 返回的 JSON 无法解析")


def _fetch_quota_sync(profile: Optional[str] = None) -> Dict[str, Any]:
    target_profile = profile or config.DEFAULT_AGY_PROFILE
    agy_bin = config.resolve_agy_binary(for_profile=target_profile)
    env = _build_agy_cli_env(target_profile)
    try:
        proc = subprocess.run(
            [agy_bin, "-p", "/usage", "--output-format", "json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=_AGY_USAGE_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("agy /usage 查询超时") from exc
    except OSError as exc:
        raise RuntimeError(f"无法执行 agy 命令: {exc}") from exc

    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = err_msg[-1] if err_msg else f"exit code {proc.returncode}"
        raise RuntimeError(f"agy /usage 执行失败: {detail}")

    payload = _parse_cli_json_stdout(proc.stdout)
    if str(payload.get("status") or "").upper() not in ("", "SUCCESS"):
        raise RuntimeError(f"agy /usage 状态异常: {payload.get('status')}")
    summary = parse_quota_summary(payload)
    return {"profile": target_profile, "endpoint": "agy-cli", "summary": summary, "groups": []}


def clear_quota_cache() -> None:
    _quota_cache["ts"] = 0.0
    _quota_cache["data"] = None
