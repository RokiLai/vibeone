"""Single-host HTTP delegation, disabled until explicitly configured.

Set the following in the host environment before starting VibeOne:
  VIBEONE_DELEGATION_SESSION  existing parent session ID in this host's database
  VIBEONE_DELEGATION_AGENTS   comma-separated worker profiles, e.g. agy,agy2
  VIBEONE_DELEGATION_SKILL    1 enables Codex or AGY delegation for that session
  VIBEONE_DELEGATION_SHA256   separate HTTP client token digest, optional with Skill
  VIBEONE_DELEGATION_EXPIRES  Unix seconds, at most 24 hours ahead
  VIBEONE_DELEGATION_PORT     optional, default 8776 on IPv4 loopback

Keep the raw token in the calling client only. Never include it in task prompts.
Use Authorization: Bearer <token> on every request. GET /v1/agents lists targets.
GET /v1/agents/agy?usage=true fetches the profile's quota windows on demand.
POST /v1/tasks requires a unique Idempotency-Key header and a JSON object with
agent (e.g. local/agy), title and instruction. Optional fields are allowed_paths,
acceptance_criteria and timeout_seconds. Retry the same request with the same key.
POST /v1/tasks/wait takes task_ids, mode (any/all) and timeout in seconds (0-300).
GET /v1/tasks/{task_id}/result returns status and the most recent submitted summary.

Two disjoint jobs, one per profile. An empty path list asks for read-only analysis. Path restrictions
are instructions to the worker, not a filesystem sandbox. Only delegate trusted work.
"""
