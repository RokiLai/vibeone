"""Pydantic request schemas for VibeOne HTTP APIs."""

from typing import Dict, List, Optional

from pydantic import BaseModel, StrictBool


class SwitchProfileRequest(BaseModel):
    profile: str
    force: bool = False
    scope: str = "client"


class ReloadProfileRequest(BaseModel):
    profile: str
    force: bool = False


class DeleteProfileRequest(BaseModel):
    profile: str
    force: bool = False


class StartProfileLoginRequest(BaseModel):
    profile: str
    backend: Optional[str] = None
    create_if_missing: bool = False
    logout_first: bool = False


class SubmitProfileLoginCodeRequest(BaseModel):
    code: str


class AuthRequest(BaseModel):
    token: str


class PasskeyRegisterVerifyRequest(BaseModel):
    id: str
    attestationObject: str
    clientDataJSON: str
    label: str = ""
    bind_token: str = ""


class PasskeyLoginVerifyRequest(BaseModel):
    id: str
    authenticatorData: str
    clientDataJSON: str
    signature: str


class ModeRequest(BaseModel):
    mode_id: str
    profile: Optional[str] = None
    session_id: Optional[str] = None


class ModelRequest(BaseModel):
    model_id: str
    profile: Optional[str] = None
    session_id: Optional[str] = None


class NewSessionRequest(BaseModel):
    workdir: Optional[str] = None
    profile: Optional[str] = None
    general: bool = False


class SwitchSessionRequest(BaseModel):
    session_id: str
    workdir: Optional[str] = None
    title: Optional[str] = None
    profile: Optional[str] = None


class SyncSessionRequest(BaseModel):
    session_id: Optional[str] = None
    force: bool = True
    profile: Optional[str] = None


class RemoveSessionRequest(BaseModel):
    session_id: str
    profile: Optional[str] = None


class ArchiveSessionsRequest(BaseModel):
    session_ids: List[str]
    profile: Optional[str] = None


class ResidentWorkdirRequest(BaseModel):
    profile: str
    workdir: str
    resident: StrictBool


class RemoveWorkdirRequest(BaseModel):
    workdir: str
    profile: Optional[str] = None


class HandoffPreviewRequest(BaseModel):
    source_profile: Optional[str] = None
    source_session_id: Optional[str] = None
    note: str = ""
    max_chars: int = 12000


class HandoffSessionRequest(BaseModel):
    target_profile: str
    source_profile: Optional[str] = None
    source_session_id: Optional[str] = None
    note: str = ""
    context_override: Optional[str] = None
    max_chars: int = 12000
    archive_source: bool = False


class PushSubscribeRequest(BaseModel):
    endpoint: str
    keys: Dict[str, str]


class PushUnsubscribeRequest(BaseModel):
    endpoint: str
