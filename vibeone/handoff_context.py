"""Pure structured context extraction, git snapshot, and prompt wrapping for session handoff."""

import os
import re
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from . import config

DEFAULT_HANDOFF_MAX_CHARS = 12000
MAX_HANDOFF_CHARS = 24000
MIN_HANDOFF_CHARS = 1000
_CONTROL_SLASH_PREFIXES = ("/compact", "/review", "/fork", "/clear")

_HANDOFF_BLOCK_RE = re.compile(
    r"<vibeone_handoff\b[^>]*>[\s\S]*?</vibeone_handoff>",
    re.IGNORECASE,
)
_USER_PROMPT_MARKER_RE = re.compile(r"^\s*\[用户当前指令\]\s*\n?")


def profile_backend(profile: str) -> str:
    return "codex" if config.is_codex_profile(profile) else "agy"


def strip_handoff_wrapper(text: str) -> str:
    """Strip injected `<vibeone_handoff>` blocks from replayed user message text."""
    raw = str(text or "")
    if "<vibeone_handoff" not in raw.lower():
        return raw
    cleaned = _HANDOFF_BLOCK_RE.sub("", raw)
    cleaned = _USER_PROMPT_MARKER_RE.sub("", cleaned.lstrip("\r\n"))
    return cleaned.strip()


def _clip_head_tail(text: str, limit: int) -> Tuple[str, bool]:
    clean = str(text or "").strip()
    if len(clean) <= limit:
        return clean, False
    if limit <= 80:
        return clean[: max(1, limit - 3)] + "...", True
    head_len = max(40, int(limit * 0.65))
    tail_len = max(20, limit - head_len - 32)
    omitted = len(clean) - head_len - tail_len
    marker = f"\n...(已截断 {omitted} 字符)...\n"
    return clean[:head_len].rstrip() + marker + clean[-tail_len:].lstrip(), True


def _one_line(text: str, limit: int = 120) -> str:
    collapsed = " ".join(str(text or "").split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: max(1, limit - 1)].rstrip() + "…"


def collect_git_context(workdir: str, timeout: float = 2.0) -> str:
    """Collect a compact git branch/status/diff-stat summary for `workdir`."""
    if not workdir or not os.path.isdir(workdir):
        return ""

    def _run_git(args: List[str]) -> Optional[str]:
        try:
            proc = subprocess.run(
                ["git", "-C", workdir, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        return proc.stdout.strip()

    branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"])
    if branch is None:
        return ""

    lines = [f"- 当前分支：`{branch}`"]
    status_out = _run_git(["status", "--short"]) or ""
    if status_out:
        status_lines = status_out.splitlines()
        shown_status = status_lines[:30]
        lines.append("- 工作区变更（`git status --short`）：")
        lines.append("```text\n" + "\n".join(shown_status) + "\n```")
        if len(status_lines) > 30:
            lines.append(f"  （其余 {len(status_lines) - 30} 条变更已省略）")
    else:
        lines.append("- 工作区状态：干净（无未提交变更）")

    diff_stat = _run_git(["diff", "--stat"]) or ""
    if diff_stat:
        diff_lines = diff_stat.splitlines()
        shown_diff = diff_lines[:20]
        lines.append("- Diff 统计（`git diff --stat`）：")
        lines.append("```text\n" + "\n".join(shown_diff) + "\n```")
    return "\n".join(lines)


def group_items_into_turns(items: List[Dict[str, Any]]) -> Tuple[List[List[Dict[str, Any]]], int]:
    turns: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    kept_count = 0

    for it in items or []:
        if not isinstance(it, dict):
            continue
        itype = str(it.get("type") or "").strip()
        if itype not in ("user", "assistant", "tool", "handoff"):
            continue
        if itype == "user":
            text = str(it.get("text") or "").strip()
            imgs = it.get("images") or []
            if not text and not imgs:
                continue
            if current:
                turns.append(current)
            current = [it]
            kept_count += 1
        elif itype == "assistant":
            text = str(it.get("text") or "").strip()
            imgs = it.get("images") or []
            if not text and not imgs:
                continue
            current.append(it)
            kept_count += 1
        elif itype == "tool":
            title = str(it.get("title") or it.get("name") or "").strip()
            if not title:
                continue
            current.append(it)
            kept_count += 1
        elif itype == "handoff":
            text = str(it.get("text") or "").strip()
            if not text:
                continue
            if current:
                turns.append(current)
                current = []
            turns.append([it])
            kept_count += 1

    if current:
        turns.append(current)
    return turns, kept_count


def _format_turn_verbatim(turn: List[Dict[str, Any]], *, per_msg_limit: int = 2600) -> Tuple[str, bool]:
    lines: List[str] = []
    truncated = False
    for it in turn:
        itype = it.get("type")
        if itype == "user":
            raw_text = strip_handoff_wrapper(str(it.get("text") or ""))
            clipped, was_cut = _clip_head_tail(raw_text, per_msg_limit)
            truncated = truncated or was_cut
            imgs = it.get("images") or []
            img_tag = f" [附带 {len(imgs)} 张图片]" if imgs else ""
            body = clipped or "(图片消息)"
            lines.append(f"**用户**{img_tag}：\n{body}")
        elif itype == "assistant":
            clipped, was_cut = _clip_head_tail(str(it.get("text") or ""), per_msg_limit)
            truncated = truncated or was_cut
            imgs = it.get("images") or []
            img_tag = f" [生成 {len(imgs)} 张图片]" if imgs else ""
            body = clipped or "(已生成图片)"
            lines.append(f"**助手**{img_tag}：\n{body}")
        elif itype == "tool":
            status = str(it.get("status") or "completed").strip()
            label = str(it.get("title") or it.get("name") or "tool").strip()
            lines.append(f"- [工具:{status}] {_one_line(label, 140)}")
        elif itype == "handoff":
            src_p = str(it.get("source_profile") or "").strip() or "prev"
            brief, was_cut = _clip_head_tail(str(it.get("text") or ""), min(900, per_msg_limit))
            truncated = truncated or was_cut
            lines.append(f"**前序交接（来自 {src_p}）**：\n{brief}")
    return "\n\n".join(lines), truncated


def _summarize_turn_brief(turn_idx: int, turn: List[Dict[str, Any]]) -> str:
    user_parts: List[str] = []
    asst_parts: List[str] = []
    tool_count = 0
    handoff_parts: List[str] = []
    for it in turn:
        itype = it.get("type")
        if itype == "user":
            txt = strip_handoff_wrapper(str(it.get("text") or ""))
            if txt:
                user_parts.append(_one_line(txt, 110))
            elif it.get("images"):
                user_parts.append("[图片]")
        elif itype == "assistant":
            txt = str(it.get("text") or "").strip()
            if txt:
                asst_parts.append(_one_line(txt, 130))
        elif itype == "tool":
            tool_count += 1
        elif itype == "handoff":
            src_p = str(it.get("source_profile") or "").strip() or "prev"
            handoff_parts.append(f"来自 {src_p} 的前序交接")

    if handoff_parts and not user_parts and not asst_parts:
        return f"- 第 {turn_idx} 轮：{'；'.join(handoff_parts)}"
    parts = [f"- 第 {turn_idx} 轮："]
    if user_parts:
        parts.append(f"用户「{' / '.join(user_parts)}」")
    if asst_parts:
        parts.append(f"→ 助手「{' / '.join(asst_parts)}」")
    if tool_count > 0:
        parts.append(f"（含 {tool_count} 次工具调用）")
    return "".join(parts)


def build_handoff_context(
    items: List[Dict[str, Any]],
    *,
    source_profile: str,
    source_session_id: str,
    source_title: str,
    workdir: str,
    note: str = "",
    max_chars: int = DEFAULT_HANDOFF_MAX_CHARS,
    git_context: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a structured, token-bounded markdown handoff summary from chat items."""
    budget = max(MIN_HANDOFF_CHARS, min(MAX_HANDOFF_CHARS, int(max_chars or DEFAULT_HANDOFF_MAX_CHARS)))
    turns, item_count = group_items_into_turns(items)

    header_sections = [
        "\n".join(
            [
                "### 交接来源信息",
                f"- 来源账号：{source_profile}（{profile_backend(source_profile)}）",
                f"- 原会话：{source_title or '未命名会话'}（ID: `{source_session_id}`）",
                f"- 工作目录：`{workdir}`",
            ]
        )
    ]
    if git_context is None:
        git_context = collect_git_context(workdir)
    if git_context:
        header_sections.append("### 当前工作区 Git 状态\n" + git_context)
    clean_note = str(note or "").strip()
    if clean_note:
        header_sections.append("### 交接补充说明\n" + clean_note)

    header_block = "\n\n".join(header_sections)
    remaining = max(320, budget - len(header_block) - 32)
    recent_budget = max(240, int(remaining * 0.75))

    recent_blocks_rev: List[str] = []
    recent_used = 0
    split_idx = len(turns)
    truncated = False

    for idx in range(len(turns) - 1, -1, -1):
        formatted, turn_cut = _format_turn_verbatim(turns[idx])
        cost = len(formatted) + (8 if recent_blocks_rev else 0)
        if not recent_blocks_rev and cost > recent_budget:
            clipped, forced_cut = _clip_head_tail(formatted, max(240, remaining - 40))
            recent_blocks_rev.append(clipped)
            recent_used = len(clipped)
            split_idx = idx
            truncated = truncated or turn_cut or forced_cut
            break
        if recent_used + cost > recent_budget:
            break
        recent_blocks_rev.append(formatted)
        recent_used += cost
        split_idx = idx
        truncated = truncated or turn_cut

    recent_blocks = list(reversed(recent_blocks_rev))
    earlier_turns = turns[:split_idx]
    earlier_lines: List[str] = []
    if earlier_turns:
        truncated = True
        earlier_budget = max(120, remaining - recent_used - 28)
        used_earlier = 0
        omitted_turns = 0
        for idx, turn in enumerate(earlier_turns, start=1):
            bullet = _summarize_turn_brief(idx, turn)
            cost = len(bullet) + 1
            if used_earlier + cost > earlier_budget:
                omitted_turns = len(earlier_turns) - idx + 1
                break
            earlier_lines.append(bullet)
            used_earlier += cost
        if omitted_turns > 0:
            earlier_lines.append(f"- （另有更早 {omitted_turns} 轮对话已省略）")

    sections = [header_block]
    if earlier_lines:
        sections.append("### 早期对话概要\n" + "\n".join(earlier_lines))
    if recent_blocks:
        sections.append("### 近期对话原文\n" + "\n\n---\n\n".join(recent_blocks))

    summary = "\n\n".join(s for s in sections if s.strip())
    return {
        "summary_markdown": summary,
        "turn_count": len(turns),
        "item_count": item_count,
        "chars": len(summary),
        "truncated": truncated,
    }


def _is_control_slash_prompt(prompt_text: str) -> bool:
    clean = (prompt_text or "").strip()
    if not clean.startswith("/"):
        return False
    head = clean.split(None, 1)[0].lower()
    return head in _CONTROL_SLASH_PREFIXES


def wrap_prompt_with_handoff(
    prompt_text: str, handoff_entry: Dict[str, Any]
) -> Tuple[str, bool]:
    """Attach `<vibeone_handoff>` context to the first non-control user prompt."""
    clean = (prompt_text or "").strip()
    if _is_control_slash_prompt(clean):
        return prompt_text, False

    src_prof = str(handoff_entry.get("source_profile") or "previous")
    src_sid = str(handoff_entry.get("source_session_id") or "")[:12]
    workdir = str(handoff_entry.get("workdir") or "")
    context = str(handoff_entry.get("context") or "").strip()
    if not context:
        return prompt_text, False

    block = (
        f'<vibeone_handoff from_profile="{src_prof}" from_session="{src_sid}" workdir="{workdir}">\n'
        "以下是从上一个会话交接过来的上下文摘要，代码改动已保存在磁盘工作目录中。"
        "请直接基于此上下文响应用户指令，无需重复复述历史。\n\n"
        f"{context}\n"
        "</vibeone_handoff>"
    )
    if clean.startswith("/"):
        return f"{clean}\n\n{block}", True
    if clean:
        return f"{block}\n\n[用户当前指令]\n{clean}", True
    return f"{block}\n\n[用户当前指令]\n请查看附带图片并结合上述交接上下文继续。", True
