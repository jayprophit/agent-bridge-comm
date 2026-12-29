# SPDX-License-Identifier: AGPL-3.0-or-later
"""Durable transactional communication service (Agent-Bridge-Comm hardening).

Stdlib only. Implements ABC-S001/S002/S004(partial)/S006/S008/S009/S010/S011/S012
foundations plus prior durable inbox/outbox/signing/dedupe/dead-letter/sync.

NOT implemented here (honest):
- vetted encryption at rest or in transit (ABC-S005; no stdlib AEAD)
- TLS termination (optional ssl wrapper lives in comm_http CLI and requires certs)
- full independent qualification / live server tests
"""
from __future__ import annotations

import hashlib
from functools import wraps
import hmac
import json
import math
import os
import secrets
import sqlite3
import ssl
import threading
import tempfile
import time
from collections import deque
from typing import Any, Callable

ACTS = frozenset({
    "INFORM", "REQUEST", "QUERY", "RESPOND", "PROPOSE", "ACCEPT", "REJECT",
    "AGREE", "DISAGREE", "CONFIRM", "DISCONFIRM", "SUBSCRIBE", "UNSUBSCRIBE",
    "NOTIFY", "BROADCAST", "DELEGATE", "INVITE", "NEGOTIATE", "COMMIT",
    "CANCEL", "RETRACT", "CORRECT", "CHALLENGE", "VERIFY", "APPROVE", "DENY",
    "ESCALATE", "WARN", "REPORT", "ACKNOWLEDGE", "HANDOFF", "DISCOVER",
    "ADVERTISE", "SYNCHRONISE", "LEARN", "TEACH", "PREDICT", "OBSERVE", "ACT",
    "CHECKPOINT", "RECOVER", "TERMINATE",
})
SCOPES = frozenset({"read", "read_all", "send", "ack", "deliver", "admin"})
MAX_FIELD = 200
MAX_PAYLOAD = 400_000
MAX_INBOX_PAGE_SIZE = 20
MAX_INBOX_PAGE_BYTES = 1_500_000
MAX_SEQUENCE = 2**63 - 1


class ServiceError(ValueError):
    pass


def canonical(obj: Any) -> str:
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as e:
        raise ServiceError("not JSON-safe: " + str(e)[:60])


def _finite_timestamp(value: Any) -> float:
    if type(value) not in (int, float):
        raise ServiceError("invalid expires_at")
    try:
        number = float(value)
    except (ValueError, OverflowError):
        raise ServiceError("invalid expires_at") from None
    if not math.isfinite(number):
        raise ServiceError("invalid expires_at")
    return number


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_text(name: str, value: Any, limit: int = MAX_FIELD) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ServiceError("invalid " + name)
    return value


def _serialized(method):
    """Protect direct callers sharing this service's SQLite connection.

    SQLite serializes statements, not ownership of a transaction on a shared
    connection. The reentrant lock is also held by the HTTP dispatch boundary.
    Never use this decorator around calls to an external delivery adapter.
    """
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return guarded


class RateLimiter:
    """Sliding-window per-key rate limiter (thread-safe, in-process)."""
    def __init__(self, limit: int = 120, window_s: float = 60.0, clock: Callable[[], float] | None = None):
        if type(limit) is not int or limit <= 0:
            raise ServiceError("invalid rate limit")
        self.limit = limit
        self.window_s = float(window_s)
        self.clock = clock or time.monotonic
        self._events: dict[str, deque] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self.clock()
        with self._lock:
            q = self._events.setdefault(key, deque())
            while q and now - q[0] >= self.window_s:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True


class CommService:
    def __init__(self, db_path: str = ":memory:", *, secret: str | None = None,
                 keys: dict[str, str] | None = None, active_key_id: str | None = None,
                 max_attempts: int = 3, clock: Callable[[], float] | None = None,
                 max_queue: int = 10_000, lease_seconds: float = 30.0,
                 crypto=None, require_encryption: bool = False):
        if type(max_attempts) is not int or not (1 <= max_attempts <= 100):
            raise ServiceError("invalid max_attempts")
        if type(max_queue) is not int or max_queue <= 0:
            raise ServiceError("invalid max_queue")
        try:
            lease_duration = _finite_timestamp(lease_seconds)
        except ServiceError:
            raise ServiceError("invalid lease_seconds") from None
        if lease_duration <= 0:
            raise ServiceError("invalid lease_seconds")
        self.max_queue = max_queue
        self.lease_seconds = lease_duration
        if require_encryption and crypto is None:
            raise ServiceError("ENCRYPTION_REQUIRED_BUT_NO_PROVIDER")
        self.crypto = crypto
        self.db_path = db_path
        self.max_attempts = max_attempts
        self.clock = clock or (lambda: time.time())
        self._lock = threading.RLock()
        # Compatibility shorthand is local to the first claim generation only.
        # Bound the cache; evicted or reissued claims require explicit tokens.
        self._execution_claims: dict[str,str] = {}
        self.keys: dict[str, str] = {}
        if keys:
            if not all(isinstance(k, str) and k and isinstance(v, str) and v for k, v in keys.items()):
                raise ServiceError("invalid keys")
            self.keys = dict(keys)
            self.active_key_id = active_key_id or next(iter(keys))
            if self.active_key_id not in self.keys:
                raise ServiceError("unknown active_key_id")
        elif secret:
            self.keys = {"k0": secret}
            self.active_key_id = "k0"
        else:
            self.active_key_id = None
        self.secret = self.keys.get(self.active_key_id) if self.active_key_id else None
        self._conn = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute("""CREATE TABLE IF NOT EXISTS messages (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id TEXT NOT NULL UNIQUE,
            dedupe_key TEXT UNIQUE,
            sender TEXT NOT NULL, recipient TEXT NOT NULL, act TEXT NOT NULL,
            payload TEXT NOT NULL, payload_digest TEXT NOT NULL,
            signature TEXT, key_id TEXT, correlation_id TEXT, reply_to TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
            expires_at REAL,
            created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(messages)")}
        for name, decl in (("key_id", "TEXT"), ("expires_at", "REAL"),
                           ("lease_owner", "TEXT"), ("lease_until", "REAL"), ("lease_id", "TEXT"),
                           ("payload_enc", "TEXT"), ("signature_version", "INTEGER NOT NULL DEFAULT 1")):
            if name not in cols:
                self._conn.execute(f"ALTER TABLE messages ADD COLUMN {name} {decl}")
        self._conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_delivery_lease_id ON messages(lease_id) WHERE lease_id IS NOT NULL")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_inbox ON messages(recipient, sequence)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_outbox ON messages(sender, sequence)")
        self._conn.execute("""CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER NOT NULL)""")
        if self._conn.execute("SELECT COUNT(*) c FROM schema_version").fetchone()["c"] == 0:
            self._conn.execute("INSERT INTO schema_version(version) VALUES (2)")
        self._conn.execute("""CREATE TABLE IF NOT EXISTS agents (
            agent_id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
            scopes TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL, expires_at REAL)""")
        agent_cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(agents)")}
        if "expires_at" not in agent_cols:
            self._conn.execute("ALTER TABLE agents ADD COLUMN expires_at REAL")
        self._conn.execute("""CREATE TABLE IF NOT EXISTS audit_log (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL,
            details TEXT NOT NULL, prev_hash TEXT NOT NULL, event_hash TEXT NOT NULL,
            created_at REAL NOT NULL)""")
        self._conn.execute("""CREATE TABLE IF NOT EXISTS executions (
            execution_key TEXT PRIMARY KEY, message_id TEXT NOT NULL,
            status TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
            lease_until REAL)""")
        ex_cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(executions)")}
        if "lease_until" not in ex_cols:
            self._conn.execute("ALTER TABLE executions ADD COLUMN lease_until REAL")
        if "claim_id" not in ex_cols:
            self._conn.execute("ALTER TABLE executions ADD COLUMN claim_id TEXT")
        if "generation" not in ex_cols:
            self._conn.execute("ALTER TABLE executions ADD COLUMN generation INTEGER NOT NULL DEFAULT 1")
        self._conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_execution_claim_id ON executions(claim_id) WHERE claim_id IS NOT NULL")
        self._conn.execute("""CREATE TABLE IF NOT EXISTS revoked_keys (
            key_id TEXT PRIMARY KEY, revoked_at REAL NOT NULL)""")
        self._conn.execute("""CREATE TABLE IF NOT EXISTS audit_anchors (
            label TEXT PRIMARY KEY, seq INTEGER NOT NULL, event_hash TEXT NOT NULL,
            created_at REAL NOT NULL)""")
        self._conn.execute("""CREATE TABLE IF NOT EXISTS execution_acceptance (
            execution_key TEXT PRIMARY KEY, status TEXT NOT NULL,
            evidence TEXT NOT NULL, reviewer TEXT NOT NULL, updated_at REAL NOT NULL)""")
        ac_cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(execution_acceptance)")}
        if "execution_generation" not in ac_cols:
            self._conn.execute("ALTER TABLE execution_acceptance ADD COLUMN execution_generation INTEGER NOT NULL DEFAULT 0")
        if "execution_claim_id" not in ac_cols:
            self._conn.execute("ALTER TABLE execution_acceptance ADD COLUMN execution_claim_id TEXT")
        self._conn.execute("""CREATE TABLE IF NOT EXISTS rate_events (
            agent_id TEXT NOT NULL, ts REAL NOT NULL)""")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_rate ON rate_events(agent_id, ts)")
        self._conn.execute("UPDATE schema_version SET version=6")

    @_serialized
    def close(self) -> None:
        self._conn.close()

    # --- identity / scopes (ABC-S001/S002) --------------------------------
    @_serialized
    def register_agent(self, agent_id: str, token: str, scopes: tuple[str, ...] | list[str],
                       expires_at: float | None = None) -> dict[str, Any]:
        _check_text("agent_id", agent_id)
        if not isinstance(token, str) or len(token) < 12:
            raise ServiceError("token must be at least 12 characters")
        if expires_at is not None:
            expires_at = _finite_timestamp(expires_at)
            if expires_at <= self.clock():
                raise ServiceError("invalid expires_at")
        scopes_set = set(scopes or ())
        if not scopes_set or not scopes_set <= SCOPES:
            raise ServiceError("invalid scopes")
        th = _digest(token)
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            if self._conn.execute("SELECT 1 FROM agents WHERE agent_id=?", (agent_id,)).fetchone():
                self._conn.execute("ROLLBACK")
                return {"ok": False, "error": "AGENT_EXISTS"}
            self._conn.execute(
                "INSERT INTO agents(agent_id, token_hash, scopes, active, created_at, expires_at) VALUES(?,?,?,1,?,?)",
                (agent_id, th, json.dumps(sorted(scopes_set)), self.clock(), expires_at))
            self._audit_tx("agent_registered", {"agent_id": agent_id, "scopes": sorted(scopes_set)})
            self._conn.execute("COMMIT")
            return {"ok": True, "agent_id": agent_id, "scopes": sorted(scopes_set)}
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    @_serialized
    def revoke_agent(self, agent_id: str) -> bool:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            cur = self._conn.execute("UPDATE agents SET active=0 WHERE agent_id=?", (agent_id,))
            if cur.rowcount:
                self._audit_tx("agent_revoked", {"agent_id": agent_id})
            self._conn.execute("COMMIT")
            return cur.rowcount == 1
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    @_serialized
    def authenticate(self, token: str | None) -> dict[str, Any] | None:
        if not isinstance(token, str) or not token:
            return None
        row = self._conn.execute("SELECT * FROM agents WHERE token_hash=? AND active=1",
                                 (_digest(token),)).fetchone()
        if not row:
            return None
        if row["expires_at"] is not None and row["expires_at"] <= self.clock():
            return None
        return {"agent_id": row["agent_id"], "scopes": json.loads(row["scopes"])}

    @_serialized
    def provision_token(self, agent_id: str) -> dict[str, Any]:
        """Rotate an agent token and return the new secret once (not stored in plaintext)."""
        _check_text("agent_id", agent_id)
        token = secrets.token_urlsafe(32)
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            cur = self._conn.execute("UPDATE agents SET token_hash=? WHERE agent_id=? AND active=1",
                                     (_digest(token), agent_id))
            if cur.rowcount != 1:
                self._conn.execute("COMMIT")
                return {"ok": False, "error": "AGENT_NOT_FOUND_OR_REVOKED"}
            self._audit_tx("agent_token_rotated", {"agent_id": agent_id})
            self._conn.execute("COMMIT")
            return {"ok": True, "agent_id": agent_id, "token": token}
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    # --- signing with key rotation (ABC-S004 partial) ---------------------
    @_serialized
    def rotate_key(self, key_id: str, new_secret: str) -> None:
        _check_text("key_id", key_id)
        if not isinstance(new_secret, str) or not new_secret:
            raise ServiceError("invalid secret")
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute("DELETE FROM revoked_keys WHERE key_id=?", (key_id,))
            self._audit_tx("signing_key_rotated", {"key_id": key_id})
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise
        self.keys[key_id] = new_secret
        self.active_key_id = key_id
        self.secret = new_secret

    @_serialized
    def revoke_key(self, key_id: str) -> dict[str, Any]:
        if not isinstance(key_id, str) or not key_id:
            raise ServiceError("invalid key_id")
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute("INSERT OR REPLACE INTO revoked_keys(key_id, revoked_at) VALUES(?,?)",
                               (key_id, self.clock()))
            self._audit_tx("key_revoked", {"key_id": key_id})
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise
        self.keys.pop(key_id, None)
        if self.active_key_id == key_id:
            self.active_key_id = next(iter(self.keys), None)
            self.secret = self.keys.get(self.active_key_id) if self.active_key_id else None
        return {"ok": True, "key_id": key_id, "active_key_id": self.active_key_id}

    def _sign(self, body: dict[str, Any], key_id: str | None = None) -> str | None:
        kid = key_id or self.active_key_id
        if not kid or kid not in self.keys:
            return None
        return hmac.new(self.keys[kid].encode("utf-8"), canonical(body).encode("utf-8"),
                        hashlib.sha256).hexdigest()

    def _row(self, r: sqlite3.Row) -> dict[str, Any]:
        out = dict(r)
        enc = out.get("payload_enc")
        if enc:
            if self.crypto is None:
                raise ServiceError("DECRYPT_FAILED_NO_PROVIDER")
            try:
                env = json.loads(enc)
                aad = canonical([out["sender"], out["recipient"], out["act"], out["message_id"]]).encode("utf-8")
                out["payload"] = json.loads(self.crypto.decrypt(env, aad=aad).decode("utf-8"))
            except Exception as e:
                raise ServiceError("DECRYPT_FAILED: " + str(e)[:60])
        else:
            out["payload"] = json.loads(out["payload"])
        return out

    @staticmethod
    def _payload_matches(row: dict[str, Any]) -> bool:
        """Recompute the digest over the decoded payload, not its stored claim."""
        try:
            digest = row["payload_digest"]
            return (isinstance(digest, str) and digest.isascii() and len(digest) == 64
                    and hmac.compare_digest(_digest(canonical(row["payload"])), digest))
        except (KeyError, TypeError, ValueError, UnicodeError, RecursionError):
            return False

    @_serialized
    def verify(self, row: dict[str, Any]) -> bool:
        if not isinstance(row, dict) or not self._payload_matches(row):
            return False
        try:
            body = {"sender": row["sender"], "recipient": row["recipient"], "act": row["act"],
                    "payload_digest": row["payload_digest"], "correlation_id": row.get("correlation_id"),
                    "reply_to": row.get("reply_to"), "dedupe_key": row.get("dedupe_key")}
            sig = row.get("signature")
            kid = row.get("key_id")
            version = row.get("signature_version", 1)
            if type(version) is not int or version not in (1, 2):
                return False
            expiry = row.get("expires_at")
            if version == 1 and expiry is not None:
                # Historic v1 expiry was not bound by the signature.
                return False
            if version == 2:
                expiry = _finite_timestamp(expiry) if expiry is not None else None
                body.update(signature_version=2, message_id=_check_text("message_id", row["message_id"]),
                            expires_at=expiry, key_id=kid)
            revoked = {r["key_id"] for r in self._conn.execute("SELECT key_id FROM revoked_keys")}
            if sig is None:
                return not self.keys and not revoked and kid is None
            if version == 2 and not isinstance(kid, str):
                return False
            if not isinstance(sig, str) or not sig.isascii() or len(sig) != 64:
                return False
            # A specified key identity must be trusted; only legacy rows with
            # no key identity can use the legacy historical-key lookup.
            if kid is not None:
                if not isinstance(kid, str) or kid in revoked or kid not in self.keys:
                    return False
                candidates = [kid]
            else:
                candidates = [k for k in self.keys if k not in revoked]
            return any(hmac.compare_digest(self._sign(body, key) or "", sig)
                       for key in candidates)
        except (KeyError, TypeError, ValueError, UnicodeError, RecursionError):
            return False

    # --- audit chain (ABC-S012) -------------------------------------------
    def _audit_tx(self, event_type: str, details: dict[str, Any]) -> None:
        last = self._conn.execute("SELECT event_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        prev = last["event_hash"] if last else "GENESIS"
        det = canonical(details)
        ev_hash = _digest(prev + "|" + event_type + "|" + det)
        self._conn.execute(
            "INSERT INTO audit_log(event_type,details,prev_hash,event_hash,created_at) VALUES(?,?,?,?,?)",
            (event_type, det, prev, ev_hash, self.clock()))

    @_serialized
    def audit(self, event_type: str, details: dict[str, Any]) -> None:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._audit_tx(event_type, details)
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    @_serialized
    def anchor_audit(self, label: str = "checkpoint") -> dict[str, Any]:
        _check_text("label", label)
        last = self._conn.execute("SELECT seq, event_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        if last is None:
            return {"ok": False, "error": "NO_AUDIT_EVENTS"}
        self._conn.execute("INSERT OR REPLACE INTO audit_anchors(label, seq, event_hash, created_at) VALUES(?,?,?,?)",
                           (label, last["seq"], last["event_hash"], self.clock()))
        return {"ok": True, "label": label, "seq": last["seq"], "event_hash": last["event_hash"]}

    @_serialized
    def verify_audit(self) -> dict[str, Any]:
        prev = "GENESIS"
        count = 0
        for r in self._conn.execute("SELECT * FROM audit_log ORDER BY seq"):
            count += 1
            expected = _digest(prev + "|" + r["event_type"] + "|" + r["details"])
            if r["prev_hash"] != prev or r["event_hash"] != expected:
                return {"ok": False, "events": count, "first_bad_seq": r["seq"]}
            prev = r["event_hash"]
        anchors = list(self._conn.execute("SELECT * FROM audit_anchors ORDER BY seq"))
        max_seq = self._conn.execute("SELECT COALESCE(MAX(seq),0) m FROM audit_log").fetchone()["m"]
        for a in anchors:
            if max_seq < a["seq"]:
                return {"ok": False, "events": count, "error": "AUDIT_TRUNCATED",
                        "anchor": a["label"], "anchor_seq": a["seq"]}
            row = self._conn.execute("SELECT event_hash FROM audit_log WHERE seq=?", (a["seq"],)).fetchone()
            if row is None or row["event_hash"] != a["event_hash"]:
                return {"ok": False, "events": count, "error": "ANCHOR_MISMATCH",
                        "anchor": a["label"], "anchor_seq": a["seq"]}
        return {"ok": True, "events": count, "anchors": len(anchors)}

    # --- send / inbox / delivery / ack ------------------------------------
    @_serialized
    def send(self, sender: str, recipient: str, act: str, payload: Any, *,
             message_id: str | None = None, correlation_id: str | None = None,
             reply_to: str | None = None, dedupe_key: str | None = None,
             expires_at: float | None = None, signature_version: int | None = None) -> dict[str, Any]:
        _check_text("sender", sender); _check_text("recipient", recipient)
        if not isinstance(act, str) or act not in ACTS:
            raise ServiceError("unknown act")
        for name, v in (("correlation_id", correlation_id), ("reply_to", reply_to),
                        ("dedupe_key", dedupe_key)):
            if v is not None: _check_text(name, v)
        now = self.clock()
        if expires_at is not None:
            expires_at = _finite_timestamp(expires_at)
        version = (2 if expires_at is not None else 1) if signature_version is None else signature_version
        if type(version) is not int or version not in (1, 2) or (version == 1 and expires_at is not None):
            raise ServiceError("invalid signature_version for expiry")
        ptext = canonical(payload)
        try:
            payload_bytes = ptext.encode("utf-8")
        except UnicodeError:
            raise ServiceError("payload is not UTF-8") from None
        if len(payload_bytes) > MAX_PAYLOAD:
            raise ServiceError("payload too large")
        pdigest = _digest(ptext)
        if message_id is None:
            seed = canonical([sender, recipient, act, pdigest, correlation_id, reply_to, dedupe_key])
            if version == 2:
                seed = canonical([sender, recipient, act, pdigest, correlation_id, reply_to,
                                  dedupe_key, version, expires_at])
            message_id = "msg-" + _digest(seed)[:24]
        elif not isinstance(message_id, str) or not message_id.strip() or len(message_id) > MAX_FIELD:
            raise ServiceError("invalid message_id")
        body = {"sender": sender, "recipient": recipient, "act": act,
                "payload_digest": pdigest, "correlation_id": correlation_id,
                "reply_to": reply_to, "dedupe_key": dedupe_key}
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = list(self._conn.execute(
                    "SELECT * FROM messages WHERE message_id=? OR (dedupe_key IS NOT NULL AND dedupe_key=?)",
                    (message_id, dedupe_key)))
                if existing:
                    same = len(existing) == 1 and all(existing[0][key] == value for key, value in
                        (("message_id", message_id), ("dedupe_key", dedupe_key), ("sender", sender),
                         ("recipient", recipient), ("act", act), ("payload_digest", pdigest),
                         ("correlation_id", correlation_id), ("reply_to", reply_to),
                         ("expires_at", expires_at), ("signature_version", version)))
                    # Never disclose another sender's message ID on a conflict.
                    result = ({"ok": True, "duplicate": True, "message_id": message_id,
                               "status": existing[0]["status"], "signature_version": version,
                               "expires_at": expires_at} if same else
                              {"ok": False, "duplicate": False, "error": "CONFLICT_REPLAY"})
                    self._conn.execute("COMMIT")
                    return result
                if expires_at is not None and expires_at <= self.clock():
                    raise ServiceError("past expires_at")
                revoked = {r["key_id"] for r in self._conn.execute("SELECT key_id FROM revoked_keys")}
                if self.active_key_id in revoked or (self.active_key_id is None and revoked):
                    raise ServiceError("NO_ACTIVE_SIGNING_KEY")
                backlog = self._conn.execute(
                    "SELECT COUNT(*) c FROM messages WHERE status IN ('queued','delivering') "
                    "AND (expires_at IS NULL OR expires_at>?)", (self.clock(),)).fetchone()["c"]
                if backlog >= self.max_queue:
                    self._conn.execute("COMMIT")
                    return {"ok": False, "duplicate": False, "error": "QUEUE_FULL"}
                if version == 2:
                    body.update(signature_version=2, message_id=message_id,
                                expires_at=expires_at, key_id=self.active_key_id)
                sig = self._sign(body)
                stored_payload = ptext
                payload_enc = None
                if self.crypto is not None:
                    aad = canonical([sender, recipient, act, message_id]).encode("utf-8")
                    try:
                        enc = self.crypto.encrypt(ptext.encode("utf-8"), aad=aad)
                    except Exception as e:
                        raise ServiceError("ENCRYPTION_FAILED: " + str(e)[:60]) from None
                    payload_enc = canonical(enc)
                    stored_payload = "null"
                self._conn.execute(
                    """INSERT INTO messages(message_id,dedupe_key,sender,recipient,act,payload,payload_enc,
                       payload_digest,signature,key_id,correlation_id,reply_to,status,expires_at,created_at,updated_at,signature_version)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'queued',?,?,?,?)""",
                    (message_id, dedupe_key, sender, recipient, act, stored_payload, payload_enc,
                     pdigest, sig, self.active_key_id, correlation_id, reply_to, expires_at, now, now, version))
                self._audit_tx("message_queued", {"message_id": message_id, "sender": sender,
                                                  "recipient": recipient, "act": act})
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        row = self._conn.execute("SELECT sequence FROM messages WHERE message_id=?", (message_id,)).fetchone()
        return {"ok": True, "duplicate": False, "message_id": message_id,
                "sequence": row["sequence"], "status": "queued",
                "signature_version": version, "expires_at": expires_at}

    def deliver_pending(self, adapter: Callable[[dict[str, Any]], Any] | None = None,
                        worker_id: str | None = None) -> dict[str, int]:
        """Claim and commit exact non-expired lease generations.

        An external adapter can have at-least-once side effects: the adapter
        must provide its own idempotency/reconciliation. These fences protect
        the SQLite delivery state, not arbitrary external execution.
        """
        worker = _check_text("worker_id", worker_id or f"w-{os.getpid()}")
        delivered = failed = 0
        with self._lock:
            now = self.clock()
            candidates = [r["message_id"] for r in self._conn.execute(
                "SELECT message_id FROM messages WHERE status='queued' AND "
                "(expires_at IS NULL OR expires_at>?) ORDER BY sequence", (now,))]
        for mid in candidates:
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    r = self._conn.execute("SELECT * FROM messages WHERE message_id=? AND status='queued'",
                                           (mid,)).fetchone()
                    now = _finite_timestamp(self.clock())
                    if r is None or (r["expires_at"] is not None and r["expires_at"] <= now):
                        self._conn.execute("COMMIT")
                        continue
                    expiry = now + self.lease_seconds
                    if not math.isfinite(expiry) or expiry <= now:
                        raise ServiceError("invalid lease interval")
                    lease_id = secrets.token_hex(16)
                    attempts = r["attempts"] + 1
                    cur = self._conn.execute(
                        "UPDATE messages SET status='delivering', lease_owner=?, lease_until=?, lease_id=?, updated_at=? "
                        "WHERE message_id=? AND status='queued'",
                        (worker, expiry, lease_id, now, mid))
                    self._conn.execute("COMMIT")
                    if cur.rowcount != 1:
                        continue
                except Exception:
                    if self._conn.in_transaction:
                        self._conn.execute("ROLLBACK")
                    raise

            # Decode after claiming, so one corrupt row cannot abort all later
            # candidates. Keep attempts and lease identity separate from the
            # callback's mutable message object.
            err = None
            try:
                msg = self._row(r)
                if not self._payload_matches(msg):
                    err = "MESSAGE_INTEGRITY_FAILED"
            except (ServiceError, TypeError, ValueError, UnicodeError, RecursionError):
                err = "MESSAGE_INTEGRITY_FAILED"
            if err is None:
                with self._lock:
                    t = self.clock()
                    current = self._conn.execute(
                        "SELECT 1 FROM messages WHERE message_id=? AND status='delivering' AND lease_id=? "
                        "AND lease_owner=? AND lease_until>? AND (expires_at IS NULL OR expires_at>?)",
                        (mid, lease_id, worker, t, t)).fetchone()
                    if current is None:
                        err = "DELIVERY_FENCE_LOST"
                    elif adapter is not None and msg.get("signature") is None:
                        err = "MESSAGE_SIGNATURE_REQUIRED"
                    elif (msg.get("signature") is not None or adapter is not None) and not self.verify(msg):
                        err = "MESSAGE_SIGNATURE_INVALID"
                if err is None and adapter is not None:
                    try:
                        if adapter(msg) is False:
                            err = "ADAPTER_REJECTED"
                    except Exception:
                        # External exception text can contain credentials/data.
                        err = "ADAPTER_ERROR"

            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    t = self.clock()
                    status = "delivered" if err is None else ("dead" if attempts >= self.max_attempts else "queued")
                    upd = self._conn.execute(
                        "UPDATE messages SET status=?, attempts=?, last_error=?, lease_owner=NULL, lease_until=NULL, "
                        "lease_id=NULL, updated_at=? WHERE message_id=? AND status='delivering' AND lease_owner=? "
                        "AND lease_id=? AND lease_until>? AND (expires_at IS NULL OR expires_at>?)",
                        (status, attempts, err, t, mid, worker, lease_id, t, t))
                    if upd.rowcount != 1:
                        # Never imply a stale callback delivered or failed the
                        # replacement claim; preserve its state and metrics.
                        self._audit_tx("delivery_fence_lost", {"message_id": mid, "worker": worker})
                    elif err is None:
                        self._audit_tx("message_delivered", {"message_id": mid, "worker": worker})
                        delivered += 1
                    else:
                        self._audit_tx("delivery_failed", {"message_id": mid, "status": status})
                        failed += 1
                    self._conn.execute("COMMIT")
                except Exception:
                    if self._conn.in_transaction:
                        self._conn.execute("ROLLBACK")
                    raise
        return {"delivered": delivered, "failed": failed}

    def recover_abandoned_deliveries(self, now: float | None = None) -> dict[str, Any]:
        """Requeue delivering rows whose worker lease expired (ABC-S016)."""
        t = _finite_timestamp(self.clock() if now is None else now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                rows = list(self._conn.execute(
                    "SELECT message_id, attempts, expires_at FROM messages WHERE status='delivering' AND lease_until IS NOT NULL AND lease_until<=?",
                    (t,)))
                recovered = 0
                for r in rows:
                    attempts = r["attempts"] + 1
                    status = ("dead" if attempts >= self.max_attempts or
                              (r["expires_at"] is not None and r["expires_at"] <= t) else "queued")
                    self._conn.execute(
                        "UPDATE messages SET status=?, attempts=?, lease_owner=NULL, lease_until=NULL, lease_id=NULL, "
                        "updated_at=? WHERE message_id=? AND status='delivering'",
                        (status, attempts, t, r["message_id"]))
                    recovered += 1
                if recovered:
                    self._audit_tx("delivery_leases_recovered", {"count": recovered})
                self._conn.execute("COMMIT")
                return {"ok": True, "recovered": recovered}
            except Exception:
                self._conn.execute("ROLLBACK"); raise

    @_serialized
    def inbox(self, recipient: str, include_acked: bool = False) -> list[dict[str, Any]]:
        _check_text("recipient", recipient)
        statuses = ("queued", "delivering", "delivered") + (("acked",) if include_acked else ())
        q = "SELECT * FROM messages WHERE recipient=? AND status IN (%s) AND (expires_at IS NULL OR expires_at>?) ORDER BY sequence" % ",".join("?" * len(statuses))
        return [self._row(r) for r in self._conn.execute(q, (recipient, *statuses, self.clock()))]

    def inbox_page(self, recipient: str, *, after_sequence: int = 0,
                   through_sequence: int | None = None, limit: int = MAX_INBOX_PAGE_SIZE) -> dict[str, Any]:
        """Bounded read-only sweep of pending inbox rows.

        Freeze a highwater on the first request so endless later arrivals cannot
        prevent restarting a sweep. An unreadable or oversized legacy row is
        represented by a sequence-only marker; it remains unacknowledged and
        can be retried on the next sweep. No queue state changes here.
        """
        _check_text("recipient", recipient)
        if (type(after_sequence) is not int or not 0 <= after_sequence <= MAX_SEQUENCE
                or type(limit) is not int or not 1 <= limit <= MAX_INBOX_PAGE_SIZE
                or (through_sequence is None and after_sequence != 0)
                or (through_sequence is not None and
                    (type(through_sequence) is not int
                     or not after_sequence <= through_sequence <= MAX_SEQUENCE))):
            raise ServiceError("invalid inbox page bounds")

        with self._lock:
            if through_sequence is None:
                through_sequence = self._conn.execute(
                    "SELECT COALESCE(MAX(sequence),0) AS highwater FROM messages WHERE recipient=?",
                    (recipient,)).fetchone()["highwater"]
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE recipient=? AND sequence>? AND sequence<=? "
                "AND status IN ('queued','delivering','delivered') AND (expires_at IS NULL OR expires_at>?) "
                "ORDER BY sequence LIMIT ?",
                (recipient, after_sequence, through_sequence, self.clock(), limit + 1))
            page: list[dict[str, Any]] = []
            # Reserve ample space for the fixed page metadata and JSON delimiters.
            remaining = MAX_INBOX_PAGE_BYTES - 1024
            has_more = False
            next_sequence = after_sequence
            for row in rows:
                if len(page) == limit:
                    has_more = True
                    break
                sequence = row["sequence"]
                marker = {"sequence": sequence, "unreadable": True}
                try:
                    item = self._row(row)
                    # A client needs the verified plaintext, not the internal
                    # storage envelope in addition to it.
                    item.pop("payload_enc", None)
                    item.pop("lease_id", None)
                    size = len(json.dumps(item, sort_keys=True, allow_nan=False).encode("utf-8")) + 2
                    if size > MAX_INBOX_PAGE_BYTES - 1024:
                        item = marker
                        size = len(json.dumps(item, sort_keys=True).encode("utf-8")) + 2
                except (ServiceError, TypeError, ValueError, UnicodeError, OverflowError, RecursionError):
                    item = marker
                    size = len(json.dumps(item, sort_keys=True).encode("utf-8")) + 2
                if size > remaining:
                    has_more = True
                    break
                page.append(item)
                remaining -= size
                next_sequence = sequence
            return {"messages": page, "after_sequence": after_sequence,
                    "through_sequence": through_sequence, "next_sequence": next_sequence,
                    "has_more": has_more, "page_version": 1}

    def get_scoped(self, message_id: str, reader: str, *, read_all: bool = False) -> tuple[bool, dict[str, Any] | None]:
        """Check row identity before decoding; (allowed, None) means not found."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM messages WHERE message_id=?", (message_id,)).fetchone()
            if row is None:
                return True, None
            if not read_all and reader not in (row["sender"], row["recipient"]):
                return False, None
            return True, self._row(row)

    @_serialized
    def outbox(self, sender: str) -> list[dict[str, Any]]:
        _check_text("sender", sender)
        return [self._row(r) for r in self._conn.execute(
            "SELECT * FROM messages WHERE sender=? ORDER BY sequence DESC", (sender,))]

    @_serialized
    def get(self, message_id: str) -> dict[str, Any] | None:
        r = self._conn.execute("SELECT * FROM messages WHERE message_id=?", (message_id,)).fetchone()
        return self._row(r) if r else None

    def ack(self, message_id: str, recipient: str, *, expected_signature: str | None = None) -> dict[str, Any]:
        _check_text("recipient", recipient)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                r = self._conn.execute("SELECT * FROM messages WHERE message_id=?", (message_id,)).fetchone()
                if r is None:
                    self._conn.execute("COMMIT"); return {"ok": False, "error": "NOT_FOUND"}
                if r["recipient"] != recipient:
                    self._conn.execute("COMMIT"); return {"ok": False, "error": "NOT_RECIPIENT"}
                if r["status"] != "acked" and r["expires_at"] is not None and r["expires_at"] <= self.clock():
                    self._conn.execute("COMMIT"); return {"ok": False, "error": "MESSAGE_EXPIRED"}
                # A signed v2 ACK must identify the exact signed row, not just
                # its reusable message ID. This closes a verify/persist/ACK race.
                if expected_signature is not None or (r["signature_version"] == 2 and r["signature"] is not None):
                    if (not isinstance(expected_signature, str) or not expected_signature.isascii()
                            or not isinstance(r["signature"], str)
                            or not hmac.compare_digest(expected_signature, r["signature"])):
                        self._conn.execute("COMMIT"); return {"ok": False, "error": "ACK_SIGNATURE_MISMATCH"}
                if r["status"] == "acked":
                    self._conn.execute("COMMIT"); return {"ok": True, "duplicate": True, "message_id": message_id}
                try:
                    message = self._row(r)
                except (ServiceError, ValueError, UnicodeError, RecursionError):
                    self._conn.execute("COMMIT"); return {"ok": False, "error": "MESSAGE_INTEGRITY_FAILED"}
                if not self._payload_matches(message):
                    self._conn.execute("COMMIT"); return {"ok": False, "error": "MESSAGE_INTEGRITY_FAILED"}
                if not self.verify(message):
                    self._conn.execute("COMMIT"); return {"ok": False, "error": "MESSAGE_SIGNATURE_INVALID"}
                if r["status"] not in ("delivered", "queued", "delivering"):
                    self._conn.execute("COMMIT"); return {"ok": False, "error": "BAD_STATE"}
                self._conn.execute("UPDATE messages SET status='acked', lease_owner=NULL, lease_until=NULL, lease_id=NULL, updated_at=? WHERE message_id=?",
                                   (self.clock(), message_id))
                self._audit_tx("message_acked", {"message_id": message_id, "recipient": recipient})
                self._conn.execute("COMMIT")
                return {"ok": True, "duplicate": False, "message_id": message_id}
            except Exception:
                self._conn.execute("ROLLBACK"); raise

    @_serialized
    def dead_letters(self) -> list[dict[str, Any]]:
        return [self._row(r) for r in self._conn.execute("SELECT * FROM messages WHERE status='dead' ORDER BY sequence")]

    @_serialized
    def retry_dead(self, message_id: str) -> dict[str, Any]:
        cur = self._conn.execute(
            "UPDATE messages SET status='queued', attempts=0, last_error=NULL, lease_owner=NULL, lease_until=NULL, lease_id=NULL, updated_at=? "
            "WHERE message_id=? AND status='dead' AND (expires_at IS NULL OR expires_at>?)",
            (self.clock(), message_id, self.clock()))
        return {"ok": cur.rowcount == 1, "message_id": message_id}

    @_serialized
    def sync(self, recipient: str, since_sequence: int = 0) -> dict[str, Any]:
        _check_text("recipient", recipient)
        if type(since_sequence) is not int or since_sequence < 0:
            raise ServiceError("invalid since_sequence")
        rows = [self._row(r) for r in self._conn.execute(
            "SELECT * FROM messages WHERE recipient=? AND sequence>? AND (expires_at IS NULL OR expires_at>?) ORDER BY sequence",
            (recipient, since_sequence, self.clock()))]
        last = max([r["sequence"] for r in rows], default=since_sequence)
        return {"messages": rows, "next_sequence": last, "count": len(rows)}

    # --- retention / backup / execution idempotency -----------------------
    @_serialized
    def prune_acked(self, older_than_s: float = 0.0) -> int:
        if not isinstance(older_than_s, (int, float)) or older_than_s < 0:
            raise ServiceError("invalid older_than_s")
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            cur = self._conn.execute(
                "DELETE FROM messages WHERE status='acked' AND updated_at<=?",
                (self.clock() - older_than_s,))
            if cur.rowcount:
                self._audit_tx("acked_pruned", {"count": cur.rowcount})
            self._conn.execute("COMMIT")
            return cur.rowcount
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def purge_expired(self) -> int:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._conn.execute("DELETE FROM messages WHERE expires_at IS NOT NULL AND expires_at<=?", (self.clock(),))
                if cur.rowcount:
                    self._audit_tx("expired_purged", {"count": cur.rowcount})
                self._conn.execute("COMMIT")
                return cur.rowcount
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    @_serialized
    def backup(self, destination: str) -> dict[str, Any]:
        if not isinstance(destination, str) or not destination:
            raise ServiceError("destination required")
        target = os.path.abspath(destination)
        def occupied():
            return any(os.path.lexists(target + suffix) for suffix in ("", "-wal", "-shm", "-journal"))
        if occupied():
            raise ServiceError("BACKUP_DESTINATION_EXISTS")
        if self._conn.in_transaction:
            raise ServiceError("BACKUP_SOURCE_TRANSACTION_ACTIVE")
        stage = None
        try:
            # A private sibling keeps publication on the same filesystem. A
            # hard link atomically refuses an occupied destination, even if
            # another writer created it after the preflight check.
            fd, stage = tempfile.mkstemp(prefix=".comm-backup-", dir=os.path.dirname(target))
            os.close(fd)
            dst = sqlite3.connect(stage)
            try:
                self._conn.backup(dst)
                if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise ServiceError("BACKUP_INTEGRITY_FAILED")
                if dst.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise ServiceError("BACKUP_FOREIGN_KEY_FAILED")
            finally:
                dst.close()
            with open(stage, "rb+") as f:
                os.fsync(f.fileno())
            size = os.path.getsize(stage)
            if occupied():
                raise ServiceError("BACKUP_DESTINATION_EXISTS")
            os.link(stage, target)
            return {"ok": True, "destination": destination, "bytes": size}
        except (OSError, sqlite3.Error):
            raise ServiceError("BACKUP_FAILED_OR_DESTINATION_OCCUPIED") from None
        finally:
            if stage is not None:
                for suffix in ("", "-wal", "-shm", "-journal"):
                    try:
                        os.unlink(stage + suffix)
                    except FileNotFoundError:
                        pass

    def _execution_deadline(self, lease_seconds):
        now = _finite_timestamp(self.clock())
        duration = self.lease_seconds if lease_seconds is None else _finite_timestamp(lease_seconds)
        deadline = now + duration
        if duration <= 0 or not math.isfinite(deadline) or deadline <= now:
            raise ServiceError("invalid execution lease interval")
        return now, deadline

    def _matches_execution_claim(self, execution_key, row, supplied, *, legacy=False):
        actual = row["claim_id"]
        if actual is None:
            # Retained pre-v6 claims can only be explicitly reconciled from
            # uncertain; never start or complete them through a worker call.
            return legacy and supplied is None
        expected = supplied
        if expected is None and row["generation"] == 1:
            expected = self._execution_claims.get(execution_key)
        return (isinstance(expected, str) and expected.isascii()
                and isinstance(actual, str) and actual.isascii()
                and hmac.compare_digest(expected, actual))

    def claim_execution(self, execution_key: str, message_id: str,
                        lease_seconds: float | None = None) -> dict[str, Any]:
        """Claim a local execution generation, not an exactly-once external effect."""
        _check_text("execution_key", execution_key); _check_text("message_id", message_id)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                now, deadline = self._execution_deadline(lease_seconds)
                existing = self._conn.execute("SELECT * FROM executions WHERE execution_key=?", (execution_key,)).fetchone()
                if existing is not None:
                    if existing["message_id"] != message_id:
                        self._conn.execute("COMMIT")
                        return {"claimed": False, "status": "conflict"}
                    if existing["status"] != "retry_ready":
                        self._conn.execute("COMMIT")
                        return {"claimed": False, "status": existing["status"], "message_id": message_id}
                    generation = existing["generation"] + 1
                    if not 2 <= generation <= MAX_SEQUENCE:
                        raise ServiceError("execution generation exhausted")
                    claim_id = secrets.token_hex(16)
                    self._conn.execute(
                        "UPDATE executions SET status='claimed', updated_at=?, lease_until=?, claim_id=?, generation=? "
                        "WHERE execution_key=? AND status='retry_ready'",
                        (now, deadline, claim_id, generation, execution_key))
                else:
                    generation = 1
                    claim_id = secrets.token_hex(16)
                    self._conn.execute(
                        "INSERT INTO executions(execution_key,message_id,status,created_at,updated_at,lease_until,claim_id,generation) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (execution_key, message_id, "claimed", now, now, deadline, claim_id, generation))
                self._audit_tx("execution_claimed", {"execution_key": execution_key, "message_id": message_id,
                                                      "generation": generation})
                self._conn.execute("COMMIT")
                if generation == 1:
                    if len(self._execution_claims) >= 4096:
                        self._execution_claims.pop(next(iter(self._execution_claims)))
                    self._execution_claims[execution_key] = claim_id
                else:
                    self._execution_claims.pop(execution_key, None)
                return {"claimed": True, "status": "claimed", "message_id": message_id,
                        "claim_id": claim_id, "generation": generation}
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def start_execution(self, execution_key: str, lease_seconds: float | None = None,
                        *, claim_id: str | None = None) -> bool:
        _check_text("execution_key", execution_key)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                now, deadline = self._execution_deadline(lease_seconds)
                row = self._conn.execute("SELECT * FROM executions WHERE execution_key=?", (execution_key,)).fetchone()
                if (row is None or row["status"] != "claimed" or row["lease_until"] is None
                        or row["lease_until"] <= now
                        or not self._matches_execution_claim(execution_key, row, claim_id)):
                    self._conn.execute("COMMIT")
                    return False
                self._conn.execute("UPDATE executions SET status='running', updated_at=?, lease_until=? WHERE execution_key=?",
                                   (now, deadline, execution_key))
                self._audit_tx("execution_started", {"execution_key": execution_key, "generation": row["generation"]})
                self._conn.execute("COMMIT")
                return True
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def reconcile_executions(self, now: float | None = None) -> list[dict[str, Any]]:
        """Mark expired active generations uncertain; block blind replay."""
        t = _finite_timestamp(self.clock() if now is None else now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                rows = list(self._conn.execute(
                    "SELECT execution_key,message_id,status,generation,claim_id FROM executions "
                    "WHERE status IN ('claimed','running') AND lease_until IS NOT NULL AND lease_until<=?", (t,)))
                for r in rows:
                    self._conn.execute("UPDATE executions SET status='uncertain', updated_at=? WHERE execution_key=?",
                                       (t, r["execution_key"]))
                    self._audit_tx("execution_uncertain", {"execution_key": r["execution_key"],
                                                           "generation": r["generation"]})
                self._conn.execute("COMMIT")
                return [{"execution_key": r["execution_key"], "message_id": r["message_id"],
                         "previous_status": r["status"], "status": "uncertain",
                         "generation": r["generation"], "claim_id": r["claim_id"]} for r in rows]
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def resolve_uncertain_execution(self, execution_key: str, outcome: str,
                                    *, expected_claim_id: str | None = None) -> bool:
        _check_text("execution_key", execution_key)
        if outcome not in ("completed", "failed", "retry"):
            raise ServiceError("invalid outcome")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM executions WHERE execution_key=?", (execution_key,)).fetchone()
                if (row is None or row["status"] != "uncertain"
                        or not self._matches_execution_claim(execution_key, row, expected_claim_id, legacy=True)):
                    self._conn.execute("COMMIT")
                    return False
                now = self.clock()
                if outcome == "retry":
                    # Keep the original key/message/generation. A fresh claim
                    # must increment it and get a different token.
                    self._conn.execute("UPDATE executions SET status='retry_ready', updated_at=?, lease_until=NULL,"
                                       "claim_id=NULL WHERE execution_key=?", (now, execution_key))
                else:
                    self._conn.execute("UPDATE executions SET status=?, updated_at=?, lease_until=NULL WHERE execution_key=?",
                                       (outcome, now, execution_key))
                self._audit_tx("execution_resolved", {"execution_key": execution_key, "outcome": outcome,
                                                       "generation": row["generation"]})
                self._conn.execute("COMMIT")
                if outcome == "retry":
                    self._execution_claims.pop(execution_key,None)
                return True
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def finish_execution(self, execution_key: str, status: str = "completed",
                         *, claim_id: str | None = None) -> bool:
        _check_text("execution_key", execution_key)
        if status not in ("completed", "failed"):
            raise ServiceError("invalid execution status")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                now = _finite_timestamp(self.clock())
                row = self._conn.execute("SELECT * FROM executions WHERE execution_key=?", (execution_key,)).fetchone()
                if (row is None or row["status"] not in ("claimed", "running")
                        or row["lease_until"] is None or row["lease_until"] <= now
                        or not self._matches_execution_claim(execution_key, row, claim_id)):
                    self._conn.execute("COMMIT")
                    return False
                self._conn.execute("UPDATE executions SET status=?, updated_at=?, lease_until=NULL WHERE execution_key=?",
                                   (status, now, execution_key))
                self._audit_tx("execution_finished", {"execution_key": execution_key, "status": status,
                                                       "generation": row["generation"]})
                self._conn.execute("COMMIT")
                return True
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    @_serialized
    def get_execution(self, execution_key: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM executions WHERE execution_key=?", (execution_key,)).fetchone()
            return dict(r) if r else None

    def record_acceptance(self, execution_key: str, status: str, evidence: str, reviewer: str,
                          *, expected_claim_id: str | None = None) -> dict[str, Any]:
        """Record local evidence, not authenticated independent acceptance."""
        if status not in ("pending", "passed", "failed"):
            raise ServiceError("invalid acceptance status")
        _check_text("execution_key", execution_key)
        _check_text("evidence", evidence, 500); _check_text("reviewer", reviewer)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM executions WHERE execution_key=?", (execution_key,)).fetchone()
                if row is None:
                    self._conn.execute("COMMIT")
                    return {"ok": False, "error": "EXECUTION_NOT_FOUND"}
                if ((status == "passed" and row["status"] != "completed")
                        or (status == "failed" and row["status"] not in ("completed","failed"))):
                    self._conn.execute("COMMIT")
                    return {"ok": False, "error": "EXECUTION_NOT_COMPLETED"}
                if status in ("passed","failed") and row["claim_id"] is None:
                    self._conn.execute("COMMIT")
                    return {"ok": False, "error": "EXECUTION_CLAIM_UNBOUND"}
                if (row["status"] in ("uncertain","retry_ready")
                        or not self._matches_execution_claim(execution_key,row,expected_claim_id,legacy=True)):
                    self._conn.execute("COMMIT")
                    return {"ok": False, "error": "EXECUTION_CLAIM_MISMATCH"}
                self._conn.execute(
                    "INSERT INTO execution_acceptance(execution_key,status,evidence,reviewer,updated_at,execution_generation,execution_claim_id) "
                    "VALUES(?,?,?,?,?,?,?) ON CONFLICT(execution_key) DO UPDATE SET status=excluded.status,evidence=excluded.evidence,"
                    "reviewer=excluded.reviewer,updated_at=excluded.updated_at,execution_generation=excluded.execution_generation,"
                    "execution_claim_id=excluded.execution_claim_id",
                    (execution_key, status, evidence, reviewer, self.clock(), row["generation"], row["claim_id"]))
                self._audit_tx("acceptance_recorded", {"execution_key": execution_key, "status": status,
                                                       "reviewer": reviewer, "evidence": evidence,
                                                       "generation": row["generation"]})
                self._conn.execute("COMMIT")
                return {"ok": True, "execution_key": execution_key, "status": status,
                        "generation": row["generation"]}
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    @_serialized
    def get_acceptance(self, execution_key: str) -> dict[str, Any] | None:
        with self._lock:
            # One SQL read binds classification to the same execution snapshot.
            row = self._conn.execute(
                "SELECT a.*,e.status AS _execution_status,e.generation AS _current_generation,"
                "e.claim_id AS _current_claim_id FROM execution_acceptance a "
                "LEFT JOIN executions e ON a.execution_key=e.execution_key WHERE a.execution_key=?",
                (execution_key,)).fetchone()
            if row is None:
                return None
            out = dict(row)
            execution_status = out.pop("_execution_status")
            current_generation = out.pop("_current_generation")
            current_claim = out.pop("_current_claim_id")
            out["current_generation_matches"] = bool(
                execution_status and execution_status not in ("uncertain","retry_ready")
                and current_claim is not None and current_generation == out["execution_generation"]
                and current_claim == out["execution_claim_id"])
            return out

    @_serialized
    def health(self) -> dict[str, Any]:
        counts = {r["status"]: r["count"] for r in self._conn.execute(
            "SELECT status, COUNT(*) AS count FROM messages GROUP BY status")}
        now = self.clock()
        oldest = self._conn.execute(
            "SELECT MIN(created_at) AS t FROM messages WHERE status IN ('queued','delivering','delivered')").fetchone()["t"]
        pending = counts.get("queued", 0) + counts.get("delivering", 0) + counts.get("delivered", 0)
        dead = counts.get("dead", 0)
        return {"ok": dead == 0, "counts": counts, "pending": pending, "dead": dead,
                "oldest_pending_age_s": None if oldest is None else round(max(0.0, now - oldest), 3),
                "signing": "hmac-sha256" if self.keys else "disabled",
                "key_id": self.active_key_id,
                "encryption": ("vetted_crypto_available" if self.crypto is not None else "not_implemented_stdlib"),
                "schema_version": self._conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()["version"],
                "audit": self.verify_audit()}


class DbRateLimiter:
    """SQLite-backed rate limiter shared across service instances (ABC-S024)."""
    def __init__(self, db_path: str, limit: int = 120, window_s: float = 60.0,
                 clock: Callable[[], float] | None = None):
        if type(limit) is not int or limit <= 0:
            raise ServiceError("invalid rate limit")
        self.db_path = db_path
        self.limit = limit
        self.window_s = float(window_s)
        self.clock = clock or time.time
        self._conn = sqlite3.connect(db_path, isolation_level=None)
        self._conn.execute("""CREATE TABLE IF NOT EXISTS rate_events (
            agent_id TEXT NOT NULL, ts REAL NOT NULL)""")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_rate ON rate_events(agent_id, ts)")

    def allow(self, key: str) -> bool:
        now = self.clock()
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute("DELETE FROM rate_events WHERE ts<=?", (now - self.window_s,))
            count = self._conn.execute("SELECT COUNT(*) c FROM rate_events WHERE agent_id=? AND ts>?",
                                       (key, now - self.window_s)).fetchone()[0]
            if count >= self.limit:
                self._conn.execute("COMMIT")
                return False
            self._conn.execute("INSERT INTO rate_events(agent_id, ts) VALUES(?,?)", (key, now))
            self._conn.execute("COMMIT")
            return True
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def close(self) -> None:
        self._conn.close()


def verified_tls_context(cafile: str | None = None) -> ssl.SSLContext:
    """TLS client context with certificate and hostname verification (ABC-S025)."""
    ctx = ssl.create_default_context(cafile=cafile)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True
    return ctx
