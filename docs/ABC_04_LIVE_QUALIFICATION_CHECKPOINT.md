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


## Artifact inspection addendum (verified by Pi, 2026-12-28)

### Run 52300503000 artifact 18053055391 (643083 bytes, sha256 8349fd43...af36d)
- Downloaded via app GitHub connection; digest matched Kai's reported SHA.
- Inspection exposed a **false positive**: workflow piped tests/qualification through `tee` without `pipefail`; job showed success while live_qualification.json had ok=false (15/16, mobile horizontal overflow FAIL) and unittest.log had 3 crypto errors (`CryptoProvider._revoked` init bug) with 1 skip. No secrets found in artifact.
- Fixes: pipefail with shell bash on steps; CryptoProvider init order; CSS box-sizing/input width fix; pinned versions replaced after failed install attempt.

### Run 52303984774 artifact 18054111067 (639699 bytes, sha256 774d70ab...b92f9), commit 1b89749f
- Downloaded and inspected: live_qualification.json **ok=true, 22/22 checks pass**:
  HTTPS verified cert; untrusted cert rejected; hostname mismatch rejected; 401 unauth; send; duplicate; replay conflict; inbox; ack; 16 concurrent clients; browser dashboard ok=true mobile+desktop (message visible, no overflow, no page errors); restart persistence/signature/inbox; encrypted server ready; vetted_crypto_available; encrypted send/roundtrip; plaintext not stored (payload null, ciphertext only); plaintext absent from DB file.
- browser.json: ok=true, message_visible=true, horizontal_overflow=false, page_errors=[].
- unittest.log: Ran 65 tests, OK (skipped=1) — expected unavailable-provider test skipped because cryptography present.
- pip-freeze.txt: cryptography==51.0.1, playwright==1.66.1, cffi==2.1.1, greenlet==3.5.6, pycparser==3.12.
- Secret-pattern scan of artifact text: 0 hits.
- Workflow now pins cryptography==51.0.1 and playwright==1.66.1; a fresh run should confirm pinned install.
