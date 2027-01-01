"""Keep the background worker session independent of the profile's focused session."""
import asyncio
import inspect
import logging
from pathlib import Path

from ..engines import SessionRuntime

logger = logging.getLogger(__name__)

DEFAULT_DELEGATION_MODE = "full-access"


def resolve_model_id(models, requested):
    """Match a requested model ID or display name against available models."""
    req = str(requested or "").strip()
    if not req:
        return None
    if not models:
        return req
    low = req.lower()
    for m in models:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("modelId") or m.get("id") or "").strip()
        if mid and mid == req:
            return mid
    for m in models:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("modelId") or m.get("id") or "").strip()
        name = str(m.get("name") or "").strip()
        if mid and (mid.lower() == low or (name and name.lower() == low)):
            return mid
    return None


async def apply_model(manager, runtime, requested):
    """Apply a task-scoped model/effort override without mutating profile defaults."""
    req = str(requested or "").strip()
    if not req:
        return
    avail = getattr(manager, "available_models", None)
    avail_list = avail if isinstance(avail, list) else []
    resolved = resolve_model_id(avail_list, req)
    if resolved is None:
        raise ValueError(f"Unsupported model: {req}")
    if getattr(manager, "backend", None) == "codex":
        runtime.current_model = resolved
        return
    if runtime.current_model != resolved:
        await manager._send_request(
            "session/set_model",
            {"sessionId": runtime.session_id, "modelId": resolved},
            timeout=10.0,
        )
        runtime.current_model = resolved


async def apply_mode(manager, runtime, mode=DEFAULT_DELEGATION_MODE):
    """Apply a task-scoped execution mode without mutating profile defaults."""
    target = str(mode or "").strip()
    if not target:
        return
    if getattr(manager, "backend", None) == "codex":
        runtime.current_mode = target
        return
    restore = getattr(manager, "_restore_acp_mode", None)
    if callable(restore):
        try:
            res = restore(runtime.session_id, target, rt=runtime)
            if inspect.isawaitable(res):
                await res
        except Exception as exc:
            if target == "plan":
                raise RuntimeError("Worker did not accept read-only mode") from exc
            logger.warning(
                "Could not apply delegation mode %s for session %s: %s",
                target,
                runtime.session_id,
                exc,
            )
    if target == "plan" and getattr(runtime, "acp_mode", "") != target:
        raise RuntimeError("Worker did not confirm read-only mode")
    if runtime.current_mode != target:
        runtime.current_mode = target


async def new_session(manager, workdir, title, model=None, mode=DEFAULT_DELEGATION_MODE):
    # reset_session can reuse or reclaim the user's empty session and move focus.
    async with manager._session_lock:
        data = await manager._send_new_session_with_recovery(workdir, allow_recovery=False)
        codex = getattr(manager, "backend", None) == "codex"
        sid = (data.get("thread") or {}).get("id") if codex else data["sessionId"]
        if not sid or sid in manager._runtimes or manager.store.get_session(sid):
            raise RuntimeError("Expected a fresh worker session")
        runtime = SessionRuntime(sid, workdir, title)
        runtime.loaded_in_acp = True
        manager._runtimes[sid] = runtime
        if codex:
            manager._apply_codex_session_meta(data, rt=runtime)
            await apply_mode(manager, runtime, mode)
            if model:
                await apply_model(manager, runtime, model)
        else:
            manager._apply_session_meta(data, rt=runtime)
            await apply_mode(manager, runtime, mode)
            if model:
                await apply_model(manager, runtime, model)
            else:
                await manager._apply_preferred_model(rt=runtime, new_session=True)
        manager.store.upsert_session(sid, workdir, title, profile=manager.current_profile)
        return runtime


async def resume(manager, sid, workdir, mode=DEFAULT_DELEGATION_MODE):
    existing = manager.store.get_session(sid)
    if (not existing or existing["profile"] != manager.current_profile
            or Path(existing["workdir"]).resolve() != Path(workdir).resolve()):
        raise RuntimeError("Child session missing or moved")
    await manager._ensure_session_loaded(sid)
    rt = manager._runtimes[sid]
    if rt.is_busy or rt.queued_prompts or Path(rt.workdir).resolve() != Path(workdir).resolve():
        raise RuntimeError("Child unavailable")
    await apply_mode(manager, rt, mode)
    return rt


def format_delegation_prompt(request):
    """Format a delegated task payload as readable Markdown for the worker session."""
    title = str(request.get("title") or "").strip()
    instruction = str(request.get("instruction") or "").strip()
    allowed_paths = [str(p).strip() for p in (request.get("allowed_paths") or []) if str(p).strip()]
    criteria = [str(c).strip() for c in (request.get("acceptance_criteria") or []) if str(c).strip()]

    lines = [
        "请独立完成以下委派，不得再次委派。遵守项目规则和审批要求。"
        "只能修改允许修改路径内的文件，未指定路径时仅允许只读分析。"
        "最后简要说明结果、修改文件、测试及遗留问题。",
        "",
        f"## 委派任务：{title}" if title else "## 委派任务",
        "",
        "### 任务说明",
        instruction,
        "",
        "### 允许修改路径",
    ]
    if allowed_paths:
        lines.extend(f"- `{p}`" for p in allowed_paths)
    else:
        lines.append("- 无（仅允许只读分析）")
    if criteria:
        lines.extend(["", "### 验收标准"])
        lines.extend(f"- {c}" for c in criteria)
    return "\n".join(lines)


async def execute(manager, runtime, request, stop=None):
    sid = runtime.session_id
    prompt = format_delegation_prompt(request)
    start = len(runtime.items)
    response = await manager.send_prompt(prompt, sid=sid)
    turn = runtime.prompt_task
    if response.get("queued") or turn is None:
        raise RuntimeError("Could not identify delegated turn")
    interrupt = asyncio.create_task(stop.wait()) if stop else None
    try:
        pending = [turn, interrupt] if interrupt else [turn]
        done, _ = await asyncio.wait(pending, timeout=request["timeout_seconds"],
                                     return_when=asyncio.FIRST_COMPLETED)
        if turn not in done:
            await manager.cancel_current_turn(sid=sid)
            await asyncio.wait([turn])
            return ("cancelled" if done else "timed_out"), ""
        if turn.cancelled():
            return "cancelled", ""
        turn.result()
    except asyncio.CancelledError:
        if runtime.prompt_task is turn and not turn.done():
            await manager.cancel_current_turn(sid=sid)
        raise
    finally:
        if interrupt:
            interrupt.cancel()

    # Stop at the next user turn, even if an interactive follow-up already ran.
    answer = ""
    seen_user = False
    for item in runtime.items[start:]:
        if item["type"] == "user":
            if seen_user:
                break
            seen_user = True
        elif item["type"] == "error":
            return "failed", ""
        elif seen_user and item["type"] == "assistant":
            answer = (item.get("text") or "").strip()
    return ("submitted", answer) if answer else ("failed", "")
