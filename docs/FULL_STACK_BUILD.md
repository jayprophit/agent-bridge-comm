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
