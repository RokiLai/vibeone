"""Keep the background worker session independent of the profile's focused session."""
import asyncio
import json
from pathlib import Path

from ..engines import SessionRuntime


async def new_session(manager, workdir, title):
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
        else:
            manager._apply_session_meta(data, rt=runtime)
            await manager._apply_preferred_model(rt=runtime)
        manager.store.upsert_session(sid, workdir, title, profile=manager.current_profile)
        return runtime


async def resume(manager, sid, workdir):
    existing = manager.store.get_session(sid)
    if (not existing or existing["profile"] != manager.current_profile
            or Path(existing["workdir"]).resolve() != Path(workdir).resolve()):
        raise RuntimeError("Child session missing or moved")
    await manager._ensure_session_loaded(sid)
    rt = manager._runtimes[sid]
    if rt.is_busy or rt.queued_prompts or Path(rt.workdir).resolve() != Path(workdir).resolve():
        raise RuntimeError("Child unavailable")
    return rt


async def execute(manager, runtime, request, stop=None):
    sid = runtime.session_id
    prompt = (
        "请独立完成以下委派，不得再次委派。遵守项目规则和审批要求。"
        "只能修改 allowed_paths 内的文件，列表为空时仅允许只读分析。"
        "最后简要说明结果、修改文件、测试及遗留问题。\n"
        + json.dumps({k: request[k] for k in (
            "title", "instruction", "allowed_paths", "acceptance_criteria"
        )}, ensure_ascii=False)
    )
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
