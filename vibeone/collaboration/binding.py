"""Session-scoped credentials for Codex and ACP. Never set credentials on the app-server process."""
import hashlib
import hmac
import secrets
import time
from pathlib import Path

from .policy import decision_guide


class SessionBinding:
    def __init__(self, dispatcher, port, expires, *, acp=False):
        self.dispatcher = dispatcher
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.expires = expires
        self._token = secrets.token_urlsafe(32)
        self._digest = hashlib.sha256(self._token.encode()).hexdigest()
        name = "AGY_SKILL.md" if acp else "SKILL.md"
        self._guide = Path(__file__).with_name(name).read_text(encoding="utf-8")
        self.ready = acp

    @property
    def skill(self):
        policy = {
            "auto": "You may delegate independent work proactively within the authorized scope.",
            "confirm": "Propose tasks when useful. Each task must wait for user approval in the UI.",
        }.get(self.dispatcher.mode, "Only delegate when the user explicitly requests collaboration.")
        return self._guide.replace("$POLICY", policy).replace("$DECISIONS", decision_guide(self.dispatcher))

    def matches(self, manager, sid, cwd):
        parent = self.dispatcher.parent
        return (self.dispatcher.mode != "off" and time.time() < self.expires and sid == parent["session_id"]
                and manager.current_profile == parent["profile"]
                and str(Path(cwd).resolve()) == str(Path(parent["workdir"]).resolve())
                and manager.store.get_session(sid) is not None
                and not self.dispatcher.tasks.is_child())

    def authorized(self, manager, digest):
        sid = self.dispatcher.parent["session_id"]
        rt = manager._runtimes.get(sid)
        return (self.ready and rt is not None and rt.is_busy
                and self.matches(manager, sid, rt.workdir)
                and hmac.compare_digest(self._digest, digest))

    def configure(self, params):
        self.ready = False
        overrides = params.setdefault("config", {})
        overrides["shell_environment_policy.set.VIBEONE_AGENT_URL"] = self.url
        overrides["shell_environment_policy.set.VIBEONE_AGENT_TOKEN"] = self._token


def get_binding(manager, sid=None):
    bindings = getattr(manager, "_delegation_bindings", None)
    if isinstance(bindings, dict):
        if sid is not None:
            found = bindings.get(sid)
            if isinstance(found, SessionBinding):
                return found
    legacy = getattr(manager, "_delegation_binding", None)
    if isinstance(legacy, SessionBinding):
        if sid is None or legacy.dispatcher.parent["session_id"] == sid:
            return legacy
    return None


def register_binding(manager, binding):
    bindings = getattr(manager, "_delegation_bindings", None)
    if not isinstance(bindings, dict):
        bindings = {}
        manager._delegation_bindings = bindings
    bindings[binding.dispatcher.parent["session_id"]] = binding


def unregister_binding(manager, sid):
    bindings = getattr(manager, "_delegation_bindings", None)
    if isinstance(bindings, dict):
        bindings.pop(sid, None)


def prepare_resume(manager, params):
    binding = get_binding(manager, params["threadId"])
    if isinstance(binding, SessionBinding) and binding.matches(manager, params["threadId"], params["cwd"]):
        binding.configure(params)
        return binding
    return None


def attach_skill(manager, params):
    binding = get_binding(manager, params["threadId"])
    if (isinstance(binding, SessionBinding) and binding.ready
            and binding.matches(manager, params["threadId"], params["cwd"])):
        params.setdefault("additionalContext", {})["vibeone-agent"] = {
            "kind": "application", "value": binding.skill,
        }
