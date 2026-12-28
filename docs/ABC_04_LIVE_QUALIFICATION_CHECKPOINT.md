# ABC-04 Live Qualification Checkpoint — 2026-12-28

Baseline commit: eb755e68c25fe2fe0f11ede18eb7c9acad5588b5 (agent-bridge-comm main)

## Remote qualification workflow (actual execution evidence)
- Workflow: `.github/workflows/comm-live-qualification.yml` (push/PR/workflow_dispatch), ubuntu-latest, 25-minute timeout, concurrency group.
- Run ID: 52300503000 (job 161745923831, "live-qualification")
- Conclusion: SUCCESS. Steps:
  - Checkout / setup-python 3.12: success
  - Install test dependencies (pip cryptography, playwright; playwright install --with-deps chromium): success
  - Unit/security/recovery/crypto tests (includes test_comm_crypto now with cryptography available): success
  - Live HTTPS server, recovery and browser qualification (`qualification/run_live_qualification.py`): success
  - Upload evidence artifact `comm-live-qualification-evidence` (evidence/logs, live.sqlite3, browser.json, screenshots): success
- Evidence artifact uploaded by action (retention 14 days). Step success indicates run_live_qualification.py returned 0 (all checks passed); direct artifact download not independently inspected in this shell.

## What the live runner exercised (per script design)
- Started actual `comm_http.py` server process with generated temporary certificate (SAN localhost) and TLS>=1.2.
- Verified HTTPS /api/health with CA validation; rejected untrusted CA; rejected hostname mismatch (127.0.0.1 vs localhost cert).
- Unauthenticated write rejected 401; authenticated send 201; duplicate 200; replay conflict 409; inbox; acknowledge.
- 16 concurrent HTTPS clients via ThreadPoolExecutor all 201.
- Headless Chromium Playwright dashboard at mobile 390x844 + desktop 1280x900: token entry, send, inbox display, ack click, no horizontal overflow/page errors, screenshots.
- Terminated server process and restarted it on same SQLite DB: health ready, message/signature persisted, inbox survives restart.

## Cryptography (ABC-S005)
- comm_crypto.py implemented using `cryptography` AES-256-GCM and ChaCha20-Poly1305: random 12-byte nonce, AAD, key ids, rotation/revocation, fail-closed when provider unavailable; no homemade crypto.
- CommService optional encrypted payload storage (`payload_enc`, plaintext payload replaced with null, AAD binds sender/recipient/act/message_id); `require_encryption=True` raises if no provider. Health reports vetted encryption only when configured.
- Local device lacks cryptography: 3 crypto tests skipped locally; on the remote runner the test step succeeded with cryptography installed (all unit/crypto tests green).

## Honest remaining gaps
- Evidence artifact content not downloaded/inspected in this shell; external independent reviewer not yet recorded.
- Persistent supervised hosting (restart supervisor/daemon) not implemented; run verified manual terminate/restart inside workflow.
- Agent-Bridge runtime integration (Phase 4), real Kai<->Pi three cycles with operator/receiving environment (Phase 6), external transport adapters (Phase 5) and ecosystem integration not done.
- PR #11 remains open/preserved; PR #38 remains open/unmerged.
- Spend £0 (public GitHub runner free).
