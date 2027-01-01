# Stop and Escalation Policy v1.0

Companion to `UNIVERSAL_ENGINEERING_PROTOCOL.md` v3.0. Applies to every Pi agent, worker, orchestrator chat and automated batch.

## 1. Principle
Continue authorised executable work autonomously. Stop only for a genuine safety, authority, resource or unrecoverable-dependency reason, and escalate with precise evidence rather than repeating the same attempt.

## 2. Mandatory STOP conditions (halt the affected action immediately)
- **Security/authority boundary:** action would bypass authentication, authorisation, branch protection, owner approval, licensing, privacy, financial control or independent acceptance.
- **Destructive/irreversible risk:** deleting repositories/history/evidence, force-pushing shared branches, overwriting uncommitted or concurrent work, rotating/revoking credentials, altering production data.
- **Expenditure:** any action that could incur cost above £0 without explicit owner authorisation.
- **Secret exposure:** credentials, tokens, private keys, personal data or confidential payloads could enter logs, artifacts, public relays or ledgers.
- **Policy/qualification weakening:** would disable/skip mandatory tests, lower gates, ignore failing mandatory checks, or misrepresent simulated/local results as operational/independent acceptance.

STOP conditions are never resolved by retrying; they require a different authorised route or owner decision.

## 3. Retry limits and escalation triggers
- Maximum **3 remediation attempts** per distinct technical blocker per session/cycle unless each attempt has materially new evidence or a different approach.
- Maximum **2 consecutive network/API timeout retries** with bounded backoff; then switch to an alternative authorised route (extension publication, GitHub Actions, browser UI, other worker) or continue unrelated work.
- Escalate when: a blocker repeats after 3 genuine attempts; required logs/credentials/entitlements are inaccessible; CI remains failing on exact head after 2 fixes; a dependency/bundle/artifact is unavailable (e.g. missing R9 bundle); an independent reviewer is unavailable; disk/RAM/time limits threaten the environment (~4 GiB free storage floor recommended); or agents would conflict on the same branch/worktree.
- Do not repeatedly report the same blocker without new evidence; continue all unaffected executable batches.

## 4. Escalation record (machine-readable minimum)
Record: blocker ID; exact repository/branch/commit/tree; failing check/job ID and concise observed error; root cause if known; attempts made (what/where/result); alternatives investigated; required external action and responsible party; affected requirements/batches; unaffected work continuing; resumption condition; evidence/artifact references. Never include secrets.

## 5. Escalation route
1. Record locally in the repository/programme blocker register.
2. Publish structured checkpoint through Agent-Bridge-Comm (or GitHub issue when comm unavailable).
3. Notify Projects orchestrator/owner with the escalation record; Hive Mind retains durable work-record where available.
4. If a genuine external dependency (permission, reviewer, R9 bundle, paid resource) blocks only part of a batch, mark that part **externally blocked** and continue independent batches.

## 6. Resume conditions
Resume automatically once the stated condition is satisfied (credential/permission granted, required artifact supplied, CI environment available, reviewer assigned) and verify the changed condition before re-running. Do not assume blockage cleared without evidence.

## 7. Reporting distinction
Clearly label each item as: completed/verified, in progress, technically blocked (self-resolvable), externally blocked (requires third party/owner/artifact), or stopped for safety/authority. Never report planned or blocked work as complete.
