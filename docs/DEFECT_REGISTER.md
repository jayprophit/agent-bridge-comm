# Permanent Defect Register — agent-bridge-comm

Each false-positive/qualification defect is permanently recorded with root cause, remediation commit and regression evidence. A green workflow is never by itself functional acceptance.

| ID | Defect | Root cause | Remediation | Regression evidence |
|---|---|---|---|---|
| ABC-Q001 | CI reported success while tests/live checks failed | shell pipeline `cmd | tee` without `pipefail` masked exit codes | workflow uses `shell: bash` + `set -euo pipefail`; `qualification/qualification_gate.py` rejects failing/incomplete evidence (commit 95fc0bad, extended later) | `test_qualification_gate.py`; gate negative-control rejects `unit_failure`, `failed_live_check` |
| ABC-Q002 | 3 crypto tests errored on runner | `CryptoProvider.__init__` called `add_key` before initialising `_revoked` | initialise `_revoked` before key registration (commit 95fc0bad) | `test_comm_crypto.py` (crypto roundtrip/rotation/revocation; runs when cryptography installed) |
| ABC-Q003 | Mobile dashboard horizontal overflow failed live browser check | unconstrained form controls exceeded 390px viewport | `box-sizing: border-box`, `width: 100%`, `min-width: 0`, overflow guards in `web/styles.css` (95fc0bad) | live check `browser_dashboard` asserts no horizontal overflow at 390x844; `browser.json` overflow=false |
| ABC-Q004 | Encrypted storage not exercised in live workflow | encrypted live path absent from qualification script | added encrypted TLS server checks: vetted health, encrypted send/roundtrip, payload null + ciphertext only, plaintext absent from DB file (95fc0bad) | live checks `encrypted_server_ready` … `plaintext_absent_from_db_file`; `test_comm_crypto.py` |
| ABC-Q005 | Test dependencies unpinned | install used latest cryptography/playwright | pinned `cryptography==51.0.1`, `playwright==1.66.1` in workflow; `pip-freeze.txt` captured and verified by gate (b294ce84) | gate rejects `wrong_dependency`; verified run 52304322957 artifact |

## Gate policy (applies to every evidence upload)
- Unit results must be machine-readable: `evidence/unittest-results.json` with `tests_run >= 70`, zero failures/errors.
- Every skip must match an allowlisted test suffix + reason; default one skip `CryptoUnavailableTests.test_provider_unavailable_fails_closed` justified because cryptography is installed on runner (the fail-closed no-provider path is separately tested by `test_require_encryption_fails_closed_without_provider`).
- Live results must contain all 22 mandatory check names, each `ok: true`, `passed == total`.
- Browser JSON must have ok true, message visible, no overflow, no page errors.
- Dependency versions must match the pinned values; secret-pattern scan must find 0 hits in text evidence.
- Negative control injects 8 separate failure classes and requires rejection of every one.
- Evidence files are hashed in `gate_result.json`; final qualification still requires human/independent acceptance separate from CI.
