# Agent-Bridge-Comm Full-Stack Build (minimal needed stack)

## Stack actually used
- **Backend:** Python 3.10+ standard library only (`sqlite3`, `http.server`, `hmac`, `hashlib`, `json`) — no Node, npm, compiler or pip packages required.
- **Database:** SQLite durable store (`comm_service.py`) — transactional outbox/inbox, sequence ordering, dedupe/replay constraints, WAL.
- **API:** JSON over HTTP (`comm_http.py`) — pure `handle_api()` routing tested without network sockets; `make_server()` for operator-run server.
- **Front end:** vanilla HTML + CSS + JavaScript (`web/index.html`, `web/styles.css`, `web/app.js`) — no build tooling or CDN; works mobile.
- **Queue tooling:** existing read-only `queue_audit.py` + `queue_audit_v2` features remains the GitHub fallback auditor.

Only pieces needed for the project are included. No unrelated frameworks/languages.

## Files
| File | Role |
|---|---|
| `comm_service.py` | CommService: send/deliver_pending/inbox/outbox/ack/dead_letters/retry_dead/sync/health/verify |
| `comm_http.py` | API routes + static serving + CLI server entrypoint |
| `web/index.html`, `web/styles.css`, `web/app.js` | Dashboard: token, send message, inbox/ack, outbox, dead letters, health |
| `test_comm_service.py`, `test_comm_http.py` | 17 tests (service + API + static/traversal) |
| `queue_audit.py`, `test_queue_audit.py`, `test_queue_audit_v2.py` | Read-only queue auditor (23 tests) |

## Security and honesty
- **Signing:** HMAC-SHA256 envelope signature when `COMM_SIGNING_SECRET` is set; signature covers sender/recipient/act/payload_digest/correlation/reply/dedupe_key. Constant-time verification.
- **Encryption:** NOT implemented — Python stdlib has no vetted AEAD. `health()["encryption"]` reports `not_implemented_stdlib`. Do not treat HMAC as confidentiality.
- **Auth:** API requires `Authorization: Bearer <token>` for all `/api/*` except `/api/health`; server refuses to start without `COMM_API_TOKEN`. Token never hardcoded in repo.
- **Replay/duplicates:** same message id/dedupe key + identical content returns idempotent duplicate; different content returns 409 `CONFLICT_REPLAY`, no second execution.
- **Delivery:** `deliver_pending(adapter)` marks delivered or retries; failure reaches dead-letter after `max_attempts`; `retry_dead` requeues. Default adapter is in-process durable inbox (no external transport claimed).
- **Not claimed:** real Kai↔Pi event-triggered delivery, WebSocket/webhook/IPC adapters, encryption, independent verification, multi-node routing. Those remain open requirements.

## HTTP API
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | service counters (`counts`, `pending`, `dead`, signing/encryption status); no auth |
| POST | `/api/messages` | `{sender,recipient,act,payload,message_id?,dedupe_key?,correlation_id?,reply_to?}` → 201 / 200 duplicate / 409 conflict |
| GET | `/api/inbox?recipient=` | queued+delivered messages for recipient |
| GET | `/api/outbox?sender=` | all messages sent by sender |
| GET | `/api/message/<id>` | message + signature verification flag |
| POST | `/api/message/<id>/ack` | `{recipient}` → ack (idempotent); 403 wrong recipient, 404 unknown |
| POST | `/api/message/<id>/retry` | requeue dead letter |
| POST | `/api/deliver` | run delivery pass over queued messages |
| GET | `/api/dead` | dead letters |
| GET | `/api/sync?recipient=&since_sequence=` | offline catch-up from sequence cursor |
| GET | `/`, `/app.js`, `/styles.css` | front end |

Run server (operator action, not auto-started): `COMM_API_TOKEN=... COMM_SIGNING_SECRET=... python3 comm_http.py --db comm_service.sqlite3 --port 8787`

## Tests evidence (local, this session)
- `cd <dir> && python3 -m unittest test_queue_audit test_queue_audit_v2 test_comm_service test_comm_http` → 40 tests OK (23 auditor + 17 service/API/front-end).
- No network, no paid services, £0 spend.

## Production hardening tranche (after review)

| ID | Status | Evidence |
|---|---|---|
| ABC-S001 | Partial implemented | Per-agent credentials (`register_agent`, revoke), hashed tokens, scopes (read/read_all/send/ack/deliver/admin); integrity signed with rotated key ids. Not full PKI; legacy shared token remains only when explicitly configured. |
| ABC-S002 | Implemented (API layer) | Recipient isolation: agents can read/ack only own inbox/outbox/messages unless `read_all`/admin; sender spoofing rejected. |
| ABC-S003 | Code path only, not qualified | Optional `--tls-cert --tls-key` wraps stdlib server socket with TLS>=1.2; no certificate provisioned, no live server run on device. |
| ABC-S004 | Partial | `rotate_key(key_id, secret)` with stored key_id per message; verification accepts old keys; full revocation/expiry of old keys not implemented. |
| ABC-S005 | Not implemented | Stdlib has no AEAD; no homemade crypto. Requires vetted library/deployment KMS. |
| ABC-S006 | Implemented (in-process) | Body size limit, payload limit, per-agent sliding-window RateLimiter (429), threaded server; distributed limits not covered. |
| ABC-S007 | Implemented | CSP/script-src 'self', nosniff, X-Frame-Options DENY, Referrer-Policy, Permissions-Policy; front end uses textContent, no inline handlers. |
| ABC-S008 | Partial implemented | `backup()` via SQLite backup API; schema_version + additive column migration; restore tested by reopening backup. Off-site retention not implemented. |
| ABC-S009 | Implemented + concurrency test | Atomic claim (`status='delivering'`) per worker; 3 concurrent workers x 6 messages delivered each exactly once in test. |
| ABC-S010 | Implemented | `expires_at` validation, inbox/sync filtering, `purge_expired()`; retention automation scheduling not implemented. |
| ABC-S011 | Foundation implemented | Atomic local claim generations bind the message ID; explicit claim token and expiry fence start/finish across DB connections. External execution idempotency and runtime wiring pending. |
| ABC-S012 | Implemented | Hash-chained append-only audit_log with `verify_audit()`; tamper test detects altered event. |
| ABC-S013 | Partial | Per-agent bearer auth + scope checks inside API; transport-level auth/mTLS and idempotent receipt verification not qualified. |
| ABC-S014 | Not implemented | No service supervision/auto-restart in this app environment (no daemons/servers started). Deployment unit files pending authorised host. |
| ABC-S015 | Not started | No independent clean-runner/browser qualification; local tests only (50 total across auditor + service). |

### Honest limits after hardening
- Still a functional local prototype, not production-qualified.
- No vetted encryption at rest/in transit; no live server started; no external transport adapters; no Agent-Bridge runtime wiring; no autonomous Kai↔Pi demonstration.
- Vetted cryptography dependency (e.g., `cryptography`/AEAD) is unavailable in this environment; do not substitute homemade crypto.

## Recovery/security additions (after hardening review ABC-S016..S025)

| ID | Status | Implementation / residual |
|---|---|---|
| ABC-S016 | Implemented + tested | Delivery leases (`lease_owner`, `lease_until`) and worker fencing on completion; `recover_abandoned_deliveries()` requeues expired claims (dead-letter at max attempts). |
| ABC-S017 | Implemented foundation + tested | `start_execution` lease; `reconcile_executions()` marks expired claims/running as `uncertain`; uncertain claims block re-claim; explicit `resolve_uncertain_execution(completed/failed/retry)` bound to the exact uncertain claim; retry preserves message identity and advances generation. Agent-Bridge execution ledger wiring still pending. |
| ABC-S018 | Implemented model + tested | Message delivery/ack status is separate from `executions` state and `execution_acceptance` records (status/evidence/reviewer). |
| ABC-S019 | Partial + tested | `anchor_audit(label)` stores seq+hash in `audit_anchors`; `verify_audit()` detects truncation and anchor mismatch. External independent anchoring (e.g., separate system/log) not implemented. |
| ABC-S020 | Implemented + tested | `revoke_key(key_id)` persisted in `revoked_keys`; verification rejects revoked-key signatures; rotation still supported. |
| ABC-S021 | Implemented + tested | Agent `expires_at` enforced in `authenticate`; `provision_token()` uses `secrets.token_urlsafe(32)` and stores only hash, returns secret once. |
| ABC-S022 | Tested | Migration test from v1 schema (no key_id/expires_at/lease columns) upgrades to schema_version 6 preserving existing messages (legacy signature version 1, additive delivery/execution lease identity). |
| ABC-S023 | Partial + tested | `max_queue` bound returns `QUEUE_FULL` (HTTP 503), payload/size caps, `purge_expired()`, `prune_acked()`; disk quota/monitoring not implemented. |
| ABC-S024 | Implemented + tested | `DbRateLimiter`: SQLite shared sliding-window limiter across multiple service instances/DB connections. |
| ABC-S025 | Partial | Server optional TLS>=1.2 wrapper + `verified_tls_context()` client context (CERT_REQUIRED, check_hostname=True, TLS>=1.2). Not live-tested with certificates/hostname on a clean runner. |

### Still required for Workstream B+
- Real live server, certificate generation, HTTPS/hostname verification, browser dashboard automation and concurrency over real HTTP must run in an authorised Codespace/clean runner (not performed here; no servers started on this device).
- Vetted authenticated encryption (ABC-S005) still requires an external cryptography dependency or KMS.
- Agent-Bridge runtime integration, three real Kai↔Pi cycles, ecosystem integration and independent verification remain outstanding.
- Current local evidence: 60 tests pass (37 service/security/recovery + 23 auditor), £0 spend.
