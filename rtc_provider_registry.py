"""RTC / real-time communication provider research registry (candidate only)."""
from __future__ import annotations
import json

PROVIDERS = {
    "livekit": {"model": "open_source_or_managed", "self_hostable": True, "voice_ai": True, "status": "candidate"},
    "openvidu": {"model": "open_source_or_managed", "self_hostable": True, "voice_ai": False, "status": "candidate"},
    "jitsi": {"model": "open_source", "self_hostable": True, "voice_ai": False, "status": "candidate"},
    "mediasoup": {"model": "open_source_sfu_library", "self_hostable": True, "voice_ai": False, "status": "candidate"},
    "daily": {"model": "managed_usage_based", "self_hostable": False, "voice_ai": True, "status": "candidate"},
    "zegocloud": {"model": "managed_usage_based", "self_hostable": False, "voice_ai": False, "status": "candidate"},
    "agora": {"model": "managed_usage_based", "self_hostable": False, "voice_ai": False, "status": "candidate"},
    "100ms": {"model": "managed_usage_based", "self_hostable": False, "voice_ai": False, "status": "candidate"},
    "dyte": {"model": "managed_usage_based", "self_hostable": False, "voice_ai": False, "status": "candidate"},
    "vapi": {"model": "managed_voice_ai", "self_hostable": False, "voice_ai": True, "status": "candidate"},
}
STATUSES = ("candidate", "researched", "configured", "tested", "qualified", "rejected")


class RTCError(ValueError):
    pass


class RTCProviderRegistry:
    def __init__(self):
        self._entries = {k: dict(v, name=k) for k, v in PROVIDERS.items()}

    def get(self, name):
        try:
            return dict(self._entries[name])
        except KeyError as exc:
            raise RTCError("unknown provider") from exc

    def transition(self, name, status, *, evidence_ref="", owner_authorised=False):
        p = self.get(name)
        if status not in STATUSES:
            raise RTCError("invalid status")
        if status in ("tested", "qualified") and not evidence_ref:
            raise RTCError("evidence required")
        if status in ("configured", "tested", "qualified"):
            if p["model"].startswith("managed") and not owner_authorised:
                raise RTCError("managed/paid provider requires owner authorisation and £0 confirmation")
            if p["model"] == "open_source_or_managed" and not owner_authorised:
                raise RTCError("owner authorisation required before configuring provider")
        p["status"] = status
        p["evidence_ref"] = evidence_ref
        self._entries[name] = p
        return dict(p)

    def self_hostable_candidates(self):
        return sorted(k for k, v in self._entries.items() if v["self_hostable"])

    def serialise(self):
        return json.dumps({"schema": "agent-bridge-comm.rtc-provider-registry.v1",
                           "entries": [self._entries[k] for k in sorted(self._entries)]},
                          sort_keys=True, separators=(",", ":"))
