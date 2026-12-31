# SPDX-License-Identifier: AGPL-3.0-or-later
"""Minimal JSON-RPC 2.0 adapters for MCP and A2A interoperability.

Stdlib only. Transport is HTTPS POST with bounded timeout and optional bearer
token. Contracts are experimental adapter conventions (not a claim of full
MCP/A2A specification conformance).
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class JsonRpcError(ValueError):
    pass


def build_jsonrpc(method: str, params: dict[str, Any], request_id: int | str) -> dict[str, Any]:
    if not isinstance(method, str) or not method or len(method) > 120:
        raise JsonRpcError("invalid method")
    if not isinstance(params, dict):
        raise JsonRpcError("params must be object")
    if isinstance(request_id, bool) or not isinstance(request_id, (int, str)):
        raise JsonRpcError("invalid request id")
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}


def parse_jsonrpc_response(data: Any) -> Any:
    if not isinstance(data, dict) or data.get("jsonrpc") != "2.0":
        raise JsonRpcError("invalid jsonrpc envelope")
    if "error" in data and data["error"] is not None:
        err = data["error"]
        raise JsonRpcError("rpc error: " + str(err.get("message", err) if isinstance(err, dict) else err)[:160])
    if "result" not in data:
        raise JsonRpcError("missing result")
    return data["result"]


class JsonRpcHttpAdapter:
    kind = "jsonrpc_http"

    def __init__(self, url: str, *, token: str | None = None, timeout: float = 15.0):
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            raise JsonRpcError("valid http(s) url required")
        self.url = url
        self.token = token
        self.timeout = float(timeout)

    def call(self, method: str, params: dict[str, Any], endpoint: str | None = None,
             request_id: int | str = 1) -> dict[str, Any]:
        body = build_jsonrpc(method, params, request_id)
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "User-Agent": "agent-bridge-comm"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(endpoint or self.url, data=json.dumps(body).encode("utf-8"),
                                     method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read(1_000_000).decode("utf-8"))
            return {"ok": True, "adapter": self.kind, "result": parse_jsonrpc_response(data)}
        except urllib.error.HTTPError as e:
            return {"ok": False, "adapter": self.kind, "status": e.code}
        except Exception as e:
            return {"ok": False, "adapter": self.kind, "error": str(e)[:160]}

    def health(self) -> dict[str, Any]:
        return {"ok": True, "kind": self.kind, "url": self.url}


class McpHttpAdapter(JsonRpcHttpAdapter):
    kind = "mcp"

    def tools_call(self, name: str, arguments: dict[str, Any], **kw) -> dict[str, Any]:
        if not isinstance(name, str) or not name or not isinstance(arguments, dict):
            raise JsonRpcError("invalid tool call")
        return self.call("tools/call", {"name": name, "arguments": arguments}, **kw)


class A2AAdapter(JsonRpcHttpAdapter):
    kind = "a2a"

    def send_message(self, message: dict[str, Any], **kw) -> dict[str, Any]:
        if not isinstance(message, dict) or not message.get("message_id"):
            raise JsonRpcError("message with message_id required")
        return self.call("message/send", {"message": message}, **kw)
