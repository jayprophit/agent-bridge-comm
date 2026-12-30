# SPDX-License-Identifier: AGPL-3.0-or-later
"""Minimal RFC 6455 WebSocket adapter (client frames) for Agent-Bridge-Comm.

Stdlib only. Supports text frames up to 65535 bytes, client masking, server
frame decoding, TLS via wss:// with verified certificates. Bounded reads and
timeouts. Pure frame codec is unit tested; live WS endpoint is out of scope of
this module's tests.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import urllib.parse
from typing import Any

from comm_adapters import AdapterError

MAX_PAYLOAD = 65535
OP_TEXT = 0x1
OP_CLOSE = 0x8


def encode_frame(payload: bytes, opcode: int = OP_TEXT, mask: bytes | None = None) -> bytes:
    if not isinstance(payload, (bytes, bytearray)):
        raise AdapterError("payload must be bytes")
    if len(payload) > MAX_PAYLOAD:
        raise AdapterError("websocket payload too large")
    if opcode not in (OP_TEXT, OP_CLOSE):
        raise AdapterError("unsupported opcode")
    mask = mask if mask is not None else os.urandom(4)
    if len(mask) != 4:
        raise AdapterError("mask must be 4 bytes")
    b0 = 0x80 | opcode
    header = bytearray([b0])
    n = len(payload)
    if n < 126:
        header.append(0x80 | n)
    elif n <= 0xFFFF:
        header.append(0x80 | 126); header.extend(struct.pack("!H", n))
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return bytes(header) + mask + masked


def decode_frame(buf: bytes) -> tuple[int, bytes, int] | None:
    """Decode one frame; return (opcode, payload, consumed) or None if incomplete."""
    if not isinstance(buf, (bytes, bytearray)) or len(buf) < 2:
        return None
    b0, b1 = buf[0], buf[1]
    if b0 & 0x70:
        raise AdapterError("reserved bits set")
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    pos = 2
    if length == 126:
        if len(buf) < 4: return None
        length = struct.unpack("!H", buf[pos:pos+2])[0]; pos += 2
    elif length == 127:
        if len(buf) < 10: return None
        length = struct.unpack("!Q", buf[pos:pos+8])[0]; pos += 8
    if length > MAX_PAYLOAD:
        raise AdapterError("websocket frame too large")
    mask = None
    if masked:
        if len(buf) < pos + 4: return None
        mask = buf[pos:pos+4]; pos += 4
    if len(buf) < pos + length:
        return None
    data = bytes(buf[pos:pos+length])
    if mask is not None:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return opcode, data, pos + length


class WebSocketAdapter:
    kind = "websocket"

    def __init__(self, url: str, *, token: str | None = None, timeout: float = 5.0,
                 cafile: str | None = None):
        if not isinstance(url, str) or not url.startswith(("ws://", "wss://")):
            raise AdapterError("ws:// or wss:// url required")
        self.url = url
        self.token = token
        self.timeout = float(timeout)
        self.cafile = cafile

    def _connect(self):
        u = urllib.parse.urlparse(self.url)
        secure = u.scheme == "wss"
        port = u.port or (443 if secure else 80)
        sock = socket.create_connection((u.hostname, port), timeout=self.timeout)
        if secure:
            ctx = ssl.create_default_context(cafile=self.cafile)
            sock = ctx.wrap_socket(sock, server_hostname=u.hostname)
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        headers = [f"GET {path} HTTP/1.1", f"Host: {u.hostname}:{port}", "Upgrade: websocket",
                   "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        if self.token:
            headers.append("Authorization: Bearer " + self.token)
        sock.sendall(("\r\n".join(headers) + "\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp and len(resp) < 8192:
            chunk = sock.recv(1024)
            if not chunk: break
            resp += chunk
        if b" 101 " not in resp.split(b"\r\n", 1)[0]:
            sock.close(); raise AdapterError("websocket handshake rejected")
        return sock

    def send(self, message: dict[str, Any], endpoint: str | None = None) -> dict[str, Any]:
        data = json.dumps(message, sort_keys=True).encode("utf-8")
        if len(data) > MAX_PAYLOAD:
            return {"ok": False, "adapter": self.kind, "error": "MESSAGE_TOO_LARGE"}
        try:
            with self._connect() as s:
                s.sendall(encode_frame(data))
                return {"ok": True, "adapter": self.kind}
        except Exception as e:
            return {"ok": False, "adapter": self.kind, "error": str(e)[:120]}

    def receive(self) -> dict[str, Any]:
        try:
            with self._connect() as s:
                buf = b""
                while True:
                    frame = decode_frame(buf)
                    if frame is not None:
                        op, payload, _ = frame
                        if op != OP_TEXT:
                            return {"ok": False, "adapter": self.kind, "error": "NOT_TEXT_FRAME"}
                        return json.loads(payload.decode("utf-8"))
                    chunk = s.recv(4096)
                    if not chunk: break
                    buf += chunk
                    if len(buf) > MAX_PAYLOAD + 14:
                        raise AdapterError("frame too large")
            return {"ok": False, "adapter": self.kind, "error": "CONNECTION_CLOSED"}
        except Exception as e:
            return {"ok": False, "adapter": self.kind, "error": str(e)[:120]}

    def health(self) -> dict[str, Any]:
        return {"ok": True, "kind": self.kind, "url": self.url}
