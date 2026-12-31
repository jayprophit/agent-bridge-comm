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

from comm_service import CommService, ServiceError, MAX_INBOX_PAGE_BYTES, MAX_INBOX_PAGE_SIZE, MAX_SEQUENCE

MAX_BODY = 1_000_000
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
STATIC_FILES = {"index.html": "text/html; charset=utf-8",
                "app.js": "application/javascript; charset=utf-8",
                "styles.css": "text/css; charset=utf-8"}


def _json(status: int, obj) -> tuple[int, dict, bytes]:
    return status, {"Content-Type": "application/json; charset=utf-8",
                    "Cache-Control": "no-store", **SECURITY_HEADERS}, json.dumps(obj, sort_keys=True).encode("utf-8")


def _wire_row(row):
    """New lease generation is internal SQLite state, not an API credential."""
    result = dict(row)
    result.pop("lease_id", None)
    return result


def _no_duplicate_keys(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k] = v
    return out


def _reject_constant(value):
    raise ValueError("invalid constant")


def _authorised(token: str | None, required: str | None) -> bool:
    if not required:
        return False
    return isinstance(token, str) and hmac.compare_digest(token, required)


def handle_api(service: CommService, method: str, path: str, query: dict,
               raw_body: bytes, bearer: str | None, required_token: str | None,
               web_dir: str | None = None, rate_limiter=None) -> tuple[int, dict, bytes]:
    path = path or "/"
    method = (method or "GET").upper()
    if path == "/api/health" and method == "GET":
        sh = service.health()
        wr = getattr(service, "worker_runner", None)
        if wr is not None:
            sh["workers"] = wr.health()
        return _json(200, {"ok": True, "service": sh})
    if path == "/api/ready" and method == "GET":
        try:
            sh = service.health()
            return _json(200, {"ok": True, "ready": True, "dead": sh.get("dead", 0),
                               "schema_version": sh.get("schema_version")})
        except Exception:
            return _json(503, {"ok": False, "ready": False})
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
        return 200, {"Content-Type": STATIC_FILES[name], "Cache-Control": "no-store", **SECURITY_HEADERS}, data
    if not path.startswith("/api/") or path == "/api/health":
        return _json(404, {"ok": False, "error": "NOT_FOUND"})
    principal = service.authenticate(bearer) if hasattr(service, "authenticate") else None
    legacy_admin = False
    if principal is None:
        if not required_token:
            # distinguish "no auth configured" from bad credentials when agents exist
            try:
                has_agents = service._conn.execute("SELECT 1 FROM agents LIMIT 1").fetchone() is not None
            except Exception:
                has_agents = False
            if not has_agents:
                return _json(503, {"ok": False, "error": "API_TOKEN_NOT_CONFIGURED"})
            return _json(401, {"ok": False, "error": "UNAUTHORISED"})
        if not _authorised(bearer, required_token):
            return _json(401, {"ok": False, "error": "UNAUTHORISED"})
        legacy_admin = True
        principal = {"agent_id": "legacy-shared-token", "scopes": ["read", "read_all", "send", "ack", "deliver", "admin"]}
    scopes = set(principal.get("scopes") or [])
    agent_id = principal.get("agent_id")
    if rate_limiter is not None and not rate_limiter.allow(agent_id or "anonymous"):
        return _json(429, {"ok": False, "error": "RATE_LIMITED"})

    def need(scope: str, own_id=None):
        if "admin" in scopes or scope in scopes:
            if own_id is not None and agent_id != own_id and "admin" not in scopes and "read_all" not in scopes:
                return False
            return True
        return False

    body = {}
    if method == "POST":
        if len(raw_body) > MAX_BODY:
            return _json(413, {"ok": False, "error": "BODY_TOO_LARGE"})
        try:
            body = (json.loads(raw_body.decode("utf-8"), object_pairs_hook=_no_duplicate_keys,
                               parse_constant=_reject_constant) if raw_body else {})
        except (ValueError, UnicodeDecodeError):
            return _json(400, {"ok": False, "error": "BAD_JSON"})
        if not isinstance(body, dict):
            return _json(400, {"ok": False, "error": "BODY_NOT_OBJECT"})

    try:
        if method == "GET" and path == "/api/inbox-page":
            # Reject ambiguous repeated parameters, unknown fields, non-integer
            # values and out-of-range cursors before selecting any data.
            if (set(query) - {"recipient", "limit", "after_sequence", "through_sequence"}
                    or any(not isinstance(v, list) or len(v) != 1 for v in query.values())):
                return _json(400, {"ok": False, "error": "BAD_PAGE_QUERY"})
            recipient = (query.get("recipient") or [""])[0]
            if not need("read") and "read_all" not in scopes:
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            if not ({"admin", "read_all"} & scopes) and agent_id != recipient:
                return _json(403, {"ok": False, "error": "FORBIDDEN_RECIPIENT"})

            def page_int(key, default, maximum):
                if key not in query:
                    return default
                raw = query[key][0]
                if (not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal()
                        or len(raw) > 19):
                    raise ServiceError("invalid inbox page bounds")
                val = int(raw)
                if val > maximum:
                    raise ServiceError("invalid inbox page bounds")
                return val

            page = service.inbox_page(
                recipient, limit=page_int("limit", MAX_INBOX_PAGE_SIZE, MAX_INBOX_PAGE_SIZE),
                after_sequence=page_int("after_sequence", 0, MAX_SEQUENCE),
                through_sequence=page_int("through_sequence", None, MAX_SEQUENCE))
            res = _json(200, {"ok": True, **page})
            if len(res[2]) > MAX_INBOX_PAGE_BYTES:
                return _json(500, {"ok": False, "error": "PAGE_SIZE_LIMIT"})
            return res
        if method == "GET" and path == "/api/inbox":
            recipient = (query.get("recipient") or [""])[0]
            if not need("read", own_id=None):
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            if "read_all" not in scopes and agent_id != recipient:
                return _json(403, {"ok": False, "error": "FORBIDDEN_RECIPIENT"})
            return _json(200, {"ok": True, "messages": [_wire_row(r) for r in service.inbox(recipient)]})
        if method == "GET" and path == "/api/outbox":
            sender = (query.get("sender") or [""])[0]
            if not need("read"):
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            if "read_all" not in scopes and agent_id != sender:
                return _json(403, {"ok": False, "error": "FORBIDDEN_SENDER"})
            return _json(200, {"ok": True, "messages": [_wire_row(r) for r in service.outbox(sender)]})
        if method == "GET" and path == "/api/dead":
            if not ({"deliver", "admin", "read_all"} & scopes):
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            return _json(200, {"ok": True, "messages": [_wire_row(r) for r in service.dead_letters()]})
        if method == "GET" and path == "/api/sync":
            recipient = (query.get("recipient") or [""])[0]
            if not need("read") or ("read_all" not in scopes and agent_id != recipient):
                return _json(403, {"ok": False, "error": "FORBIDDEN_RECIPIENT"})
            try:
                since = int((query.get("since_sequence") or ["0"])[0])
            except ValueError:
                return _json(400, {"ok": False, "error": "BAD_SINCE"})
            sync = service.sync(recipient, since)
            sync["messages"] = [_wire_row(r) for r in sync["messages"]]
            return _json(200, {"ok": True, **sync})
        if method == "GET" and path.startswith("/api/message/"):
            mid = path[len("/api/message/"):]
            if not ({"read", "read_all"} & scopes):
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            allowed, row = service.get_scoped(mid, agent_id, read_all="read_all" in scopes)
            if not allowed:
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            if row is None:
                return _json(404, {"ok": False, "error": "NOT_FOUND"})
            if "read_all" not in scopes and agent_id != row.get("recipient"):
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            return _json(200, {"ok": True, "message": _wire_row(row), "signature_valid": service.verify(row)})
        if method == "POST" and path == "/api/messages":
            for field in ("sender", "recipient", "act"):
                if not isinstance(body.get(field), str):
                    return _json(400, {"ok": False, "error": "INVALID_FIELD_TYPE"})
            for field in ("message_id", "correlation_id", "reply_to", "dedupe_key"):
                if body.get(field) is not None and not isinstance(body.get(field), str):
                    return _json(400, {"ok": False, "error": "INVALID_FIELD_TYPE"})
            if "send" not in scopes:
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            if "admin" not in scopes and str(body.get("sender", "")) != agent_id:
                return _json(403, {"ok": False, "error": "FORBIDDEN_SENDER"})
            res = service.send(str(body.get("sender", "")), str(body.get("recipient", "")),
                               str(body.get("act", "")), body.get("payload"),
                               message_id=body.get("message_id"), correlation_id=body.get("correlation_id"),
                               reply_to=body.get("reply_to"), dedupe_key=body.get("dedupe_key"),
                               expires_at=body.get("expires_at"),
                               signature_version=body.get("signature_version"))
            if not res.get("ok"):
                return _json(503 if res.get("error") == "QUEUE_FULL" else 409, res)
            return _json(200 if res.get("duplicate") else 201, res)
        if method == "POST" and path.startswith("/api/message/") and path.endswith("/ack"):
            mid = path[len("/api/message/"):-len("/ack")]
            if "ack" not in scopes:
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            if "admin" not in scopes and str(body.get("recipient", "")) != agent_id:
                return _json(403, {"ok": False, "error": "FORBIDDEN_RECIPIENT"})
            res = service.ack(mid, str(body.get("recipient", "")),
                              expected_signature=body.get("expected_signature"))
            if not res.get("ok"):
                code = {"NOT_FOUND": 404, "NOT_RECIPIENT": 403, "BAD_STATE": 409,
                        "ACK_SIGNATURE_MISMATCH": 409}.get(res.get("error"), 400)
                return _json(code, res)
            return _json(200, res)
        if method == "POST" and path.startswith("/api/message/") and path.endswith("/retry"):
            mid = path[len("/api/message/"):-len("/retry")]
            if not ({"deliver", "admin"} & scopes):
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            res = service.retry_dead(mid)
            return _json(200 if res.get("ok") else 404, res)
        if method == "POST" and path == "/api/deliver":
            if not ({"deliver", "admin"} & scopes):
                return _json(403, {"ok": False, "error": "FORBIDDEN"})
            return _json(200, {"ok": True, **service.deliver_pending()})
        return _json(404, {"ok": False, "error": "NOT_FOUND"})
    except ServiceError as e:
        return _json(400, {"ok": False, "error": str(e)[:120]})
    except Exception:
        return _json(500, {"ok": False, "error": "INTERNAL_ERROR"})


def make_server(host: str, port: int, service: CommService, token: str | None,
                web_dir: str | None, rate_limiter=None) -> ThreadingHTTPServer:
    import threading as _threading
    api_lock = _threading.Lock()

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
            with api_lock:
                status, headers, payload = handle_api(
                    service, method, parsed.path, parse_qs(parsed.query, keep_blank_values=True), raw, bearer, token, web_dir, rate_limiter)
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
    ap.add_argument("--tls-cert", default="")
    ap.add_argument("--tls-key", default="")
    ap.add_argument("--rate-limit", type=int, default=120)
    ap.add_argument("--encryption-required", action="store_true")
    ap.add_argument("--crypto-keys-env", default="COMM_CRYPTO_KEYS")
    ap.add_argument("--crypto-active-key", default="")
    ap.add_argument("--workers", action="store_true")
    ap.add_argument("--worker-interval", type=float, default=2.0)
    ap.add_argument("--backup-dir", default=os.environ.get("COMM_BACKUP_DIR", ""))
    ap.add_argument("--backup-interval", type=float, default=300.0)
    args = ap.parse_args(argv)
    token = os.environ.get(args.token_env, "")
    if not token:
        print("Refusing to start: API token env not set.", file=sys.stderr)
        return 2
    secret = os.environ.get(args.secret_env) or None
    crypto = None
    keys_env = os.environ.get(args.crypto_keys_env, "")
    if args.encryption_required and not keys_env:
        print("Refusing to start: encryption required but crypto keys env missing.", file=sys.stderr)
        return 2
    if keys_env:
        import base64
        from comm_crypto import CryptoProvider
        try:
            raw = json.loads(keys_env)
            keys = {str(k): base64.b64decode(str(v), validate=True) for k, v in raw.items()}
            crypto = CryptoProvider(keys, active_key_id=args.crypto_active_key or None)
        except Exception as e:
            print("Invalid crypto key configuration: " + str(e)[:120], file=sys.stderr)
            return 2
    service = CommService(args.db, secret=secret, crypto=crypto,
                          require_encryption=args.encryption_required)
    runner = None
    if args.workers or args.backup_dir:
        from comm_workers import WorkerRunner
        runner = WorkerRunner(service, interval=args.worker_interval,
                              backup_dir=args.backup_dir or None,
                              backup_interval=args.backup_interval)
        runner.startup_recovery()
        runner.start()
        service.worker_runner = runner
    from comm_service import RateLimiter
    server = make_server(args.host, args.port, service, token, args.web, RateLimiter(args.rate_limit))
    if args.tls_cert or args.tls_key:
        if not (args.tls_cert and args.tls_key):
            print("Both --tls-cert and --tls-key are required.", file=sys.stderr)
            return 2
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(args.tls_cert, args.tls_key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        scheme = "https"
    else:
        scheme = "http"
    print(f"Listening on {scheme}://{args.host}:{args.port}", flush=True)
    import signal, threading
    def _graceful(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()
    try:
        signal.signal(signal.SIGTERM, _graceful)
        signal.signal(signal.SIGINT, _graceful)
    except Exception:
        pass
    try:
        server.serve_forever()
    finally:
        if runner is not None:
            runner.stop()
        server.server_close()
        service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
