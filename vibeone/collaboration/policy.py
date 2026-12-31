"""Decision guidance shared by the Codex and ACP session bindings."""
from typing import Literal

Strategy = Literal["balanced", "save_lead", "save_total", "speed", "quality"]
DEFAULT_STRATEGY = "balanced"

OBJECTIVES = {
    "balanced": "Balance quality, elapsed time and quota. Delegate substantial independent work.",
    "save_lead": (
        "Conserve lead quota. The current account is the lead regardless of engine; minimize lead "
        "quota usage while preserving quality. Within delegation permissions, default to delegating "
        "complete units—investigation, design, coding, debugging, tests and review (using another "
        "worker where useful)—and require concise evidence reports. Keep decisions, contracts, "
        "integration and independent targeted verification with the lead; avoid pulling full logs or "
        "duplicating worker work. Dynamically evaluate all available models, efforts and comparable "
        "quota pools without default bias, staying conservative with AGY Claude pools even at high "
        "percentages. Prefer targeted revisions in the original task context within limits; after a "
        "terminal state, adjust or split scope and try other eligible models or accounts respecting "
        "explicit choices, authorized scope and dependencies while skipping exhausted resources—no "
        "blind retries—before falling back to lead execution."
    ),
    "save_total": "Minimize combined usage. Prefer local execution when briefing, duplicated "
                  "context and review outweigh the benefit. Batch related work.",
    "speed": "Minimize elapsed time. Parallelize independent work early and handle critical "
             "dependencies locally while workers run.",
    "quality": "Prioritize correctness. Use strong reasoning for risky work and consider an "
               "independent read-only review of critical changes.",
}


def strategy_for(dispatcher):
    value = getattr(dispatcher, "strategy", None)
    return value if isinstance(value, str) and value in OBJECTIVES else DEFAULT_STRATEGY


def decision_guide(dispatcher):
    return f"""Within the delegation permissions above, apply this objective only:
{OBJECTIVES[strategy_for(dispatcher)]}
Before delegating, compare expected work with dispatch, review and rework costs. Avoid
fragmentation. Give each worker a complete unit, minimal context, scope, tests and acceptance criteria.
Use the exact agent id returned by discovery. Check node_id, role and workdir before assigning work.
Select workspace_id from the member's workspaces using the user's explicit project first, then the
task's project, then the marked default. Ask if ambiguous. Never substitute a different directory
for an unauthorized request. The project label is metadata only. Use empty allowed_paths for read access.
Paths are relative to that member's workspace. A non-local node runs on another device.
For dependent work, wait for acceptance and pass prerequisite task IDs in depends_on.
Never assume local files are available there. On disconnect wait for the original task ID.
Check availability and remaining quota for candidate accounts. Compare only equivalent windows.
Honor explicit user choices. For each new task choose an available model and effort dynamically
from that account's list and explicitly set "model" to its exact ID. Use lower effort for routine
work and higher effort for complex, high-risk or costly-to-redo changes. If the list is unavailable,
disclose the fallback to the account default. Never invent IDs or substitute a requested model.
For every task assignment, proactively generate and set a concise, meaningful "group_title" (and a
short "group_id" or "project" when helpful) so tasks are never left ungrouped. Reuse the exact same
group_title/group_id for tasks in the same batch or stage, and generate a fresh group name for each
new batch or topic.
Briefly report account, model, effort, quota if known and selection rationale. Prefer wait over polling.
Inspect relevant changes and independently verify acceptance before accepting. Request targeted
revisions on the original task. Separate measured usage from estimates. Never equate quota
percentages or context occupancy with billed tokens or claim net savings without a baseline."""
