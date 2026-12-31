# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pluggable transport adapters for Agent-Bridge-Comm (universal participants).

Any connected agent/app/model/sub-agent can be a participant; transports can
be added or removed at runtime through AdapterRegistry without changing the
core service or identity/lifecycle contracts.

Stdlib only. Outbound webhook requires HTTPS by default and bounded timeouts;
file-drop provides local IPC / offline store-and-forward.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any


class AdapterError(ValueError):
    pass


class FileDropAdapter:
    """Local filesystem transport with atomic writes and offline queueing."""
    kind = "file_drop"

    def __init__(self, directory: str):
        if not directory or not isinstance(directory, str):
            raise AdapterError("directory required")
        self.directory = directory
        os.makedirs(self.directory, exist_ok=True)

    def send(self, message: dict[str, Any], endpoint: str | None = None) -> dict[str, Any]:
        if not isinstance(message, dict) or not message.get("message_id"):
            raise AdapterError("message with message_id required")
        name = f"{time.time_ns()}-{message['message_id']}.json"
        fd, tmp = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(message, f, sort_keys=True)
                f.flush(); os.fsync(f.fileno())
            dest = os.path.join(self.directory, name)
            os.replace(tmp, dest)
        except Exception:
            try: os.unlink(tmp)
            except OSError: pass
            raise
        return {"ok": True, "adapter": self.kind, "file": name}

    def receive(self, limit: int = 50) -> list[dict[str, Any]]:
        out = []
        for name in sorted(os.listdir(self.directory))[:limit]:
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(self.directory, name)) as f:
                    out.append(json.load(f))
            except Exception:
                continue
        return out

    def health(self) -> dict[str, Any]:
        return {"ok": os.path.isdir(self.directory), "kind": self.kind,
                "pending_files": len([n for n in os.listdir(self.directory) if n.endswith(".json")])
                if os.path.isdir(self.directory) else 0}


class WebhookAdapter:
    """Outbound JSON webhook transport (HTTPS enforced unless explicitly allowed)."""
    kind = "webhook"

    def __init__(self, url: str, *, token: str | None = None, timeout: float = 10.0,
                 allow_http: bool = False):
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            raise AdapterError("valid http(s) url required")
        if url.startswith("http://") and not allow_http:
            raise AdapterError("HTTPS required for webhook adapter")
        self.url = url
        self.token = token
        self.timeout = float(timeout)
        self.allow_http = allow_http

    def send(self, message: dict[str, Any], endpoint: str | None = None) -> dict[str, Any]:
        data = json.dumps(message, sort_keys=True).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": "agent-bridge-comm"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(endpoint or self.url, data=data, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return {"ok": 200 <= r.status < 300, "adapter": self.kind, "status": r.status}
        except urllib.error.HTTPError as e:
            return {"ok": False, "adapter": self.kind, "status": e.code}
        except Exception as e:
            return {"ok": False, "adapter": self.kind, "error": str(e)[:120]}

    def health(self) -> dict[str, Any]:
        return {"ok": True, "kind": self.kind, "url": self.url}


class AdapterRegistry:
    """Runtime add/remove registry of named transport adapters."""
    def __init__(self):
        self._adapters: dict[str, Any] = {}

    def register(self, name: str, adapter: Any, *, replace: bool = False) -> dict[str, Any]:
        if not isinstance(name, str) or not name or len(name) > 80:
            raise AdapterError("invalid adapter name")
        if not hasattr(adapter, "send") or not callable(adapter.send):
            raise AdapterError("adapter must implement send()")
        if name in self._adapters and not replace:
            raise AdapterError("adapter already registered")
        self._adapters[name] = adapter
        return {"ok": True, "name": name, "kind": getattr(adapter, "kind", "custom")}

    def unregister(self, name: str) -> bool:
        return self._adapters.pop(name, None) is not None

    def get(self, name: str) -> Any:
        if name not in self._adapters:
            raise AdapterError("unknown adapter: " + str(name)[:40])
        return self._adapters[name]

    def deliver(self, name: str, message: dict[str, Any], endpoint: str | None = None) -> dict[str, Any]:
        return self.get(name).send(message, endpoint)

    def list(self) -> list[dict[str, Any]]:
        out = []
        for name in sorted(self._adapters):
            a = self._adapters[name]
            try: h = a.health() if hasattr(a, "health") else {"ok": True}
            except Exception as e: h = {"ok": False, "error": str(e)[:80]}
            out.append({"name": name, "kind": getattr(a, "kind", "custom"), "health": h})
        return out
