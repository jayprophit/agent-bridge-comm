# SPDX-License-Identifier: AGPL-3.0-or-later
"""Durable transactional communication service (ABC-04 stdlib backend).

Uses SQLite for transactional outbox/inbox storage, HMAC-SHA256 message
signing (when a secret is configured), duplicate suppression, replay
protection, delivery attempts, dead-letter handling, acknowledgements,
offline sync and health indicators.

Encryption at rest / private encrypted transport is NOT implemented here:
Python's standard library has no vetted AEAD. Do not treat HMAC signing as
confidentiality.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import time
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
MAX_FIELD = 200
MAX_PAYLOAD = 400_000


class ServiceError(ValueError):
    pass


def canonical(obj: Any) -> str:
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as e:
        raise ServiceError("not JSON-safe: " + str(e)[:60])


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_text(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_FIELD:
        raise ServiceError("invalid " + name)
    return value


class CommService:
    def __init__(self, db_path: str = ":memory:", *, secret: str | None = None,
                 max_attempts: int = 3, clock: Callable[[], float] | None = None):
        if type(max_attempts) is not int or not (1 <= max_attempts <= 100):
            raise ServiceError("invalid max_attempts")
        self.db_path = db_path
        self.secret = secret
        self.max_attempts = max_attempts
        self.clock = clock or (lambda: time.time())
        self._conn = sqlite3.connect(db_path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("""CREATE TABLE IF NOT EXISTS messages (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id TEXT NOT NULL UNIQUE,
            dedupe_key TEXT UNIQUE,
            sender TEXT NOT NULL, recipient TEXT NOT NULL, act TEXT NOT NULL,
            payload TEXT NOT NULL, payload_digest TEXT NOT NULL,
            signature TEXT, correlation_id TEXT, reply_to TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
            created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_inbox ON messages(recipient, sequence)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_outbox ON messages(sender, sequence)")

    def close(self) -> None:
        self._conn.close()

    def _sign(self, body: dict[str, Any]) -> str | None:
        if not self.secret:
            return None
        return hmac.new(self.secret.encode("utf-8"), canonical(body).encode("utf-8"),
                        hashlib.sha256).hexdigest()

    def _row(self, r: sqlite3.Row) -> dict[str, Any]:
        out = dict(r)
        out["payload"] = json.loads(out["payload"])
        return out

    def verify(self, row: dict[str, Any]) -> bool:
        if not self.secret:
            return row.get("signature") is None
        body = {"sender": row["sender"], "recipient": row["recipient"], "act": row["act"],
                "payload_digest": row["payload_digest"], "correlation_id": row.get("correlation_id"),
                "reply_to": row.get("reply_to"), "dedupe_key": row.get("dedupe_key")}
        expected = self._sign(body)
        return isinstance(row.get("signature"), str) and hmac.compare_digest(expected or "", row["signature"])

    def send(self, sender: str, recipient: str, act: str, payload: Any, *,
             message_id: str | None = None, correlation_id: str | None = None,
             reply_to: str | None = None, dedupe_key: str | None = None) -> dict[str, Any]:
        _check_text("sender", sender)
        _check_text("recipient", recipient)
        if act not in ACTS:
            raise ServiceError("unknown act")
        for name, v in (("correlation_id", correlation_id), ("reply_to", reply_to),
                        ("dedupe_key", dedupe_key)):
            if v is not None:
                _check_text(name, v)
        ptext = canonical(payload)
        if len(ptext) > MAX_PAYLOAD:
            raise ServiceError("payload too large")
        pdigest = _digest(ptext)
        if message_id is None:
            seed = canonical([sender, recipient, act, pdigest, correlation_id, reply_to, dedupe_key])
            message_id = "msg-" + _digest(seed)[:24]
        elif not isinstance(message_id, str) or not message_id.strip() or len(message_id) > MAX_FIELD:
            raise ServiceError("invalid message_id")
        body = {"sender": sender, "recipient": recipient, "act": act,
                "payload_digest": pdigest, "correlation_id": correlation_id,
                "reply_to": reply_to, "dedupe_key": dedupe_key}
        sig = self._sign(body)
        now = self.clock()
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self._conn.execute(
                "SELECT * FROM messages WHERE message_id=? OR (dedupe_key IS NOT NULL AND dedupe_key=?)",
                (message_id, dedupe_key)).fetchone()
            if existing is not None:
                same = (existing["message_id"] == message_id and existing["sender"] == sender
                        and existing["recipient"] == recipient and existing["act"] == act
                        and existing["payload_digest"] == pdigest)
                if dedupe_key is not None and existing["dedupe_key"] == dedupe_key:
                    same = same or (existing["sender"] == sender and existing["recipient"] == recipient
                                    and existing["act"] == act and existing["payload_digest"] == pdigest)
                self._conn.execute("COMMIT")
                if same:
                    return {"ok": True, "duplicate": True, "message_id": existing["message_id"],
                            "status": existing["status"]}
                return {"ok": False, "duplicate": False, "error": "CONFLICT_REPLAY",
                        "message_id": existing["message_id"]}
            self._conn.execute(
                """INSERT INTO messages(message_id,dedupe_key,sender,recipient,act,payload,
                   payload_digest,signature,correlation_id,reply_to,status,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,'queued',?,?)""",
                (message_id, dedupe_key, sender, recipient, act, ptext, pdigest, sig,
                 correlation_id, reply_to, now, now))
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise
        row = self._conn.execute("SELECT * FROM messages WHERE message_id=?", (message_id,)).fetchone()
        return {"ok": True, "duplicate": False, "message_id": message_id,
                "sequence": row["sequence"], "status": "queued"}

    def deliver_pending(self, adapter: Callable[[dict[str, Any]], Any] | None = None) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT * FROM messages WHERE status='queued' ORDER BY sequence").fetchall()
        delivered = failed = 0
        for r in rows:
            msg = self._row(r)
            err = None
            try:
                if adapter is not None:
                    res = adapter(msg)
                    if res is False:
                        raise RuntimeError("adapter rejected message")
            except Exception as e:  # transport failure -> retry or dead-letter
                err = str(e)[:200]
            now = self.clock()
            self._conn.execute("BEGIN IMMEDIATE")
            if err is None:
                self._conn.execute(
                    "UPDATE messages SET status='delivered', attempts=attempts+1, last_error=NULL, updated_at=? WHERE message_id=?",
                    (now, msg["message_id"]))
                delivered += 1
            else:
                attempts = msg["attempts"] + 1
                status = "dead" if attempts >= self.max_attempts else "queued"
                self._conn.execute(
                    "UPDATE messages SET status=?, attempts=?, last_error=?, updated_at=? WHERE message_id=?",
                    (status, attempts, err, now, msg["message_id"]))
                failed += 1
            self._conn.execute("COMMIT")
        return {"delivered": delivered, "failed": failed}

    def inbox(self, recipient: str, include_acked: bool = False) -> list[dict[str, Any]]:
        _check_text("recipient", recipient)
        statuses = ("queued", "delivered", "acked") if include_acked else ("queued", "delivered")
        q = "SELECT * FROM messages WHERE recipient=? AND status IN (%s) ORDER BY sequence" % ",".join("?" * len(statuses))
        return [self._row(r) for r in self._conn.execute(q, (recipient, *statuses))]

    def outbox(self, sender: str) -> list[dict[str, Any]]:
        _check_text("sender", sender)
        return [self._row(r) for r in self._conn.execute(
            "SELECT * FROM messages WHERE sender=? ORDER BY sequence DESC", (sender,))]

    def get(self, message_id: str) -> dict[str, Any] | None:
        r = self._conn.execute("SELECT * FROM messages WHERE message_id=?", (message_id,)).fetchone()
        return self._row(r) if r else None

    def ack(self, message_id: str, recipient: str) -> dict[str, Any]:
        _check_text("recipient", recipient)
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            r = self._conn.execute("SELECT * FROM messages WHERE message_id=?", (message_id,)).fetchone()
            if r is None:
                self._conn.execute("COMMIT")
                return {"ok": False, "error": "NOT_FOUND"}
            if r["recipient"] != recipient:
                self._conn.execute("COMMIT")
                return {"ok": False, "error": "NOT_RECIPIENT"}
            if r["status"] == "acked":
                self._conn.execute("COMMIT")
                return {"ok": True, "duplicate": True, "message_id": message_id}
            if r["status"] not in ("delivered", "queued"):
                self._conn.execute("COMMIT")
                return {"ok": False, "error": "BAD_STATE"}
            self._conn.execute(
                "UPDATE messages SET status='acked', updated_at=? WHERE message_id=?",
                (self.clock(), message_id))
            self._conn.execute("COMMIT")
            return {"ok": True, "duplicate": False, "message_id": message_id}
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def dead_letters(self) -> list[dict[str, Any]]:
        return [self._row(r) for r in self._conn.execute(
            "SELECT * FROM messages WHERE status='dead' ORDER BY sequence")]

    def retry_dead(self, message_id: str) -> dict[str, Any]:
        cur = self._conn.execute(
            "UPDATE messages SET status='queued', attempts=0, last_error=NULL, updated_at=? WHERE message_id=? AND status='dead'",
            (self.clock(), message_id))
        return {"ok": cur.rowcount == 1, "message_id": message_id}

    def sync(self, recipient: str, since_sequence: int = 0) -> dict[str, Any]:
        _check_text("recipient", recipient)
        if type(since_sequence) is not int or since_sequence < 0:
            raise ServiceError("invalid since_sequence")
        rows = [self._row(r) for r in self._conn.execute(
            "SELECT * FROM messages WHERE recipient=? AND sequence>? ORDER BY sequence",
            (recipient, since_sequence))]
        last = max([r["sequence"] for r in rows], default=since_sequence)
        return {"messages": rows, "next_sequence": last, "count": len(rows)}

    def health(self) -> dict[str, Any]:
        counts = {r["status"]: r["count"] for r in self._conn.execute(
            "SELECT status, COUNT(*) AS count FROM messages GROUP BY status")}
        now = self.clock()
        oldest = self._conn.execute(
            "SELECT MIN(created_at) AS t FROM messages WHERE status IN ('queued','delivered')").fetchone()["t"]
        pending = counts.get("queued", 0) + counts.get("delivered", 0)
        dead = counts.get("dead", 0)
        return {"ok": dead == 0, "counts": counts, "pending": pending, "dead": dead,
                "oldest_pending_age_s": None if oldest is None else round(max(0.0, now - oldest), 3),
                "signing": "hmac-sha256" if self.secret else "disabled",
                "encryption": "not_implemented_stdlib"}
