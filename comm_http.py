# SPDX-License-Identifier: AGPL-3.0-or-later
"""HTTP API + static front-end server for the Agent-Bridge-Comm service.

Stdlib only (http.server, sqlite3). `handle_api` is a pure routing function
that is unit-tested without binding a network socket. The CLI server can be
started by an operator, but this project does not auto-start background servers
on the device.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from comm_service import CommService, ServiceError

MAX_BODY = 1_000_000
STATIC_FILES = {"index.html": "text/html; charset=utf-8",
                "app.js": "application/javascript; charset=utf-8",
                "styles.css": "text/css; charset=utf-8"}


def _json(status: int, obj) -> tuple[int, dict, bytes]:
    return status, {"Content-Type": "application/json; charset=utf-8",
                    "Cache-Control": "no-store"}, json.dumps(obj, sort_keys=True).encode("utf-8")


def _authorised(token: str | None, required: str | None) -> bool:
    if not required:
        return False
    return isinstance(token, str) and hmac.compare_digest(token, required)


def handle_api(service: CommService, method: str, path: str, query: dict,
               raw_body: bytes, bearer: str | None, required_token: str | None,
               web_dir: str | None = None) -> tuple[int, dict, bytes]:
    path = path or "/"
    method = (method or "GET").upper()
    if path == "/api/health" and method == "GET":
        return _json(200, {"ok": True, "service": service.health()})
    if path in ("/", "/index.html", "/app.js", "/styles.css") and method == "GET":
        name = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
        if not web_dir:
            return _json(404, {"ok": False, "error": "STATIC_DISABLED"})
        full = os.path.join(web_dir, name)
        if not os.path.isfile(full):
            return _json(404, {"ok": False, "error": "NOT_FOUND"})
        with open(full, "rb") as f:
            data = f.read(MAX_BODY + 1)
        if len(data) > MAX_BODY:
            return _json(500, {"ok": False, "error": "STATIC_TOO_LARGE"})
        return 200, {"Content-Type": STATIC_FILES[name], "Cache-Control": "no-store"}, data
    if not path.startswith("/api/") or path == "/api/health":
        return _json(404, {"ok": False, "error": "NOT_FOUND"})
    if not required_token:
        return _json(503, {"ok": False, "error": "API_TOKEN_NOT_CONFIGURED"})
    if not _authorised(bearer, required_token):
        return _json(401, {"ok": False, "error": "UNAUTHORISED"})

    body = {}
    if method == "POST":
        if len(raw_body) > MAX_BODY:
            return _json(413, {"ok": False, "error": "BODY_TOO_LARGE"})
        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except (ValueError, UnicodeDecodeError):
            return _json(400, {"ok": False, "error": "BAD_JSON"})
        if not isinstance(body, dict):
            return _json(400, {"ok": False, "error": "BODY_NOT_OBJECT"})

    try:
        if method == "GET" and path == "/api/inbox":
            recipient = (query.get("recipient") or [""])[0]
            return _json(200, {"ok": True, "messages": service.inbox(recipient)})
        if method == "GET" and path == "/api/outbox":
            sender = (query.get("sender") or [""])[0]
            return _json(200, {"ok": True, "messages": service.outbox(sender)})
        if method == "GET" and path == "/api/dead":
            return _json(200, {"ok": True, "messages": service.dead_letters()})
        if method == "GET" and path == "/api/sync":
            recipient = (query.get("recipient") or [""])[0]
            try:
                since = int((query.get("since_sequence") or ["0"])[0])
            except ValueError:
                return _json(400, {"ok": False, "error": "BAD_SINCE"})
            return _json(200, {"ok": True, **service.sync(recipient, since)})
        if method == "GET" and path.startswith("/api/message/"):
            mid = path[len("/api/message/"):]
            row = service.get(mid)
            if row is None:
                return _json(404, {"ok": False, "error": "NOT_FOUND"})
            return _json(200, {"ok": True, "message": row, "signature_valid": service.verify(row)})
        if method == "POST" and path == "/api/messages":
            res = service.send(str(body.get("sender", "")), str(body.get("recipient", "")),
                               str(body.get("act", "")), body.get("payload"),
                               message_id=body.get("message_id"), correlation_id=body.get("correlation_id"),
                               reply_to=body.get("reply_to"), dedupe_key=body.get("dedupe_key"))
            if not res.get("ok"):
                return _json(409, res)
            return _json(200 if res.get("duplicate") else 201, res)
        if method == "POST" and path.startswith("/api/message/") and path.endswith("/ack"):
            mid = path[len("/api/message/"):-len("/ack")]
            res = service.ack(mid, str(body.get("recipient", "")))
            if not res.get("ok"):
                code = {"NOT_FOUND": 404, "NOT_RECIPIENT": 403, "BAD_STATE": 409}.get(res.get("error"), 400)
                return _json(code, res)
            return _json(200, res)
        if method == "POST" and path.startswith("/api/message/") and path.endswith("/retry"):
            mid = path[len("/api/message/"):-len("/retry")]
            res = service.retry_dead(mid)
            return _json(200 if res.get("ok") else 404, res)
        if method == "POST" and path == "/api/deliver":
            return _json(200, {"ok": True, **service.deliver_pending()})
        return _json(404, {"ok": False, "error": "NOT_FOUND"})
    except ServiceError as e:
        return _json(400, {"ok": False, "error": str(e)[:120]})
    except Exception:
        return _json(500, {"ok": False, "error": "INTERNAL_ERROR"})


def make_server(host: str, port: int, service: CommService, token: str | None,
                web_dir: str | None) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _serve(self, method: str):
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            if length < 0 or length > MAX_BODY + 1:
                self.send_response(413)
                self.end_headers()
                return
            raw = self.rfile.read(length) if length else b""
            auth = self.headers.get("Authorization") or ""
            bearer = auth[7:] if auth.startswith("Bearer ") else None
            status, headers, payload = handle_api(
                service, method, parsed.path, parse_qs(parsed.query), raw, bearer, token, web_dir)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(payload)

        def do_GET(self):
            self._serve("GET")

        def do_POST(self):
            self._serve("POST")

        def log_message(self, fmt, *args):
            return

    return ThreadingHTTPServer((host, port), Handler)


def main(argv=None) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=os.path.join(here, "comm_service.sqlite3"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--web", default=os.path.join(here, "web"))
    ap.add_argument("--token-env", default="COMM_API_TOKEN")
    ap.add_argument("--secret-env", default="COMM_SIGNING_SECRET")
    args = ap.parse_args(argv)
    token = os.environ.get(args.token_env, "")
    if not token:
        print("Refusing to start: API token env not set.", file=sys.stderr)
        return 2
    secret = os.environ.get(args.secret_env) or None
    service = CommService(args.db, secret=secret)
    server = make_server(args.host, args.port, service, token, args.web)
    print(f"Listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    finally:
        server.server_close()
        service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
