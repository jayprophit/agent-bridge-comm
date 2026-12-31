# SPDX-License-Identifier: AGPL-3.0-or-later
"""Additional transport adapters/primitives: SSE, local Unix-socket IPC, GitHub.

All adapters share the same message dict contract used by comm_adapters.
Stdlib only; network operations use bounded timeouts and never log secrets.
"""
from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.request
from typing import Any, Iterable

from comm_adapters import AdapterError


def parse_sse_lines(lines: Iterable[str], max_events: int = 100) -> list[dict[str, Any]]:
    """Parse Server-Sent Events text lines into decoded JSON event dicts."""
    events, data_lines, count = [], [], 0
    def flush():
        nonlocal data_lines, count
        if not data_lines:
            return
        raw = "\n".join(data_lines)
        data_lines = []
        try:
            events.append(json.loads(raw))
        except ValueError:
            events.append({"event": "unparsed", "data": raw[:2000]})
        count += 1
    for raw in lines:
        line = raw.rstrip("\r\n")
        if line == "":
            flush()
            if count >= max_events:
                break
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif line.startswith(":"):
            continue
    flush()
    return events[:max_events]


class SseAdapter:
    kind = "sse"

    def __init__(self, url: str, *, token: str | None = None, timeout: float = 15.0):
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            raise AdapterError("valid SSE url required")
        self.url = url
        self.token = token
        self.timeout = float(timeout)

    def receive(self, max_events: int = 100) -> list[dict[str, Any]]:
        headers = {"Accept": "text/event-stream", "User-Agent": "agent-bridge-comm"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(self.url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                lines = (r.readline().decode("utf-8", "replace") for _ in range(10000))
                return parse_sse_lines(lines, max_events=max_events)
        except Exception as e:
            return [{"event": "error", "error": str(e)[:160]}]

    def send(self, message: dict[str, Any], endpoint: str | None = None) -> dict[str, Any]:
        return {"ok": False, "adapter": self.kind, "error": "SSE_IS_INBOUND_ONLY"}

    def health(self) -> dict[str, Any]:
        return {"ok": True, "kind": self.kind, "url": self.url}


class LocalUnixSocketAdapter:
    kind = "unix_socket"

    def __init__(self, socket_path: str, *, timeout: float = 5.0):
        if not isinstance(socket_path, str) or not socket_path or "\x00" in socket_path:
            raise AdapterError("invalid socket path")
        if socket_path.startswith("/") and ".." in socket_path:
            raise AdapterError("invalid socket path")
        self.socket_path = socket_path
        self.timeout = float(timeout)

    def send(self, message: dict[str, Any], endpoint: str | None = None) -> dict[str, Any]:
        data = (json.dumps(message, sort_keys=True) + "\n").encode("utf-8")
        if len(data) > 1_000_000:
            raise AdapterError("message too large for local socket")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(self.timeout)
                s.connect(endpoint or self.socket_path)
                s.sendall(data)
                return {"ok": True, "adapter": self.kind}
        except Exception as e:
            return {"ok": False, "adapter": self.kind, "error": str(e)[:120]}

    def health(self) -> dict[str, Any]:
        return {"ok": os.path.exists(self.socket_path), "kind": self.kind}


def build_github_issue_payload(message: dict[str, Any]) -> dict[str, Any]:
    """Build a sanitized GitHub issue payload for queue/fallback delivery."""
    mid = str(message.get("message_id") or "")
    act = str(message.get("act") or "REPORT")
    sender = str(message.get("sender") or "unknown")[:80]
    recipient = str(message.get("recipient") or "unknown")[:80]
    if not mid or len(mid) > 100:
        raise AdapterError("message_id required")
    body = {
        "message_id": mid, "sender": sender, "recipient": recipient, "act": act,
        "payload": message.get("payload"), "signature": message.get("signature"),
        "signature_version": message.get("signature_version", 1),
    }
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return {"title": f"[{act}] {mid}", "body": "<!-- eb-msg:" + mid + " -->\n```json\n" + text + "\n```",
            "labels": ["engineering-bridge", "eb-transport"]}


class GitHubIssueAdapter:
    kind = "github_issue"

    def __init__(self, repo: str, *, token_env: str = "GITHUB_TOKEN", timeout: float = 15.0):
        if not isinstance(repo, str) or "/" not in repo:
            raise AdapterError("repo owner/name required")
        self.repo = repo
        self.token_env = token_env
        self.timeout = float(timeout)

    def send(self, message: dict[str, Any], endpoint: str | None = None) -> dict[str, Any]:
        token = os.environ.get(self.token_env, "").strip()
        if not token:
            return {"ok": False, "adapter": self.kind, "error": "NO_CREDENTIAL_REF"}
        payload = build_github_issue_payload(message)
        url = endpoint or f"https://api.github.com/repos/{self.repo}/issues"
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Authorization": "Bearer " + token,
                                              "Accept": "application/vnd.github+json",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
                return {"ok": True, "adapter": self.kind, "issue": data.get("number")}
        except urllib.error.HTTPError as e:
            return {"ok": False, "adapter": self.kind, "status": e.code}
        except Exception as e:
            return {"ok": False, "adapter": self.kind, "error": str(e)[:120]}

    def health(self) -> dict[str, Any]:
        return {"ok": bool(os.environ.get(self.token_env)), "kind": self.kind, "repo": self.repo}
