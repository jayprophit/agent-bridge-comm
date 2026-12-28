# ABC-03 Auditor v2 Checkpoint + PR #11 status (2026-12-28)

## Published to agent-bridge-comm main: commit 7084784685458a053c886b24c0a2e3cb7353db07
Files: queue_audit.py (v2), test_queue_audit_v2.py.
- Backward-compatible: all 14 legacy tests pass unchanged; 9 new tests; 23/23 local.
- Implemented remediations:
  - F001 AuditConfig repo allowlist / configurable labels.
  - F002 multiple programmes; F003 protocol-version allowlist.
  - F005 configurable pagination + resumable checkpoint dict.
  - F004/F008 optional HMAC-SHA256 envelope signature verification hook + strict require_signature mode (username remains default identity; not full PKI).
  - F010 queue_health + delivery_health indicators; CLI exits 0 only if both healthy; empty queue is queue_health.empty and not ok.
  - F011 optional scoped report IDs = sha256(programme|publisher|cycle|digest)[:24]; legacy default preserved.
  - F012 optional strict review_sha256 = sha256(inner review body); legacy default preserved.
- NOT implemented here (honest residual): F006 delivery/ack service, F007 private transport, F009 verifiable receipt references. Read-only boundary preserved; queue records untouched.
- Live network audit from this shell could not be re-run at checkpoint time due GitHub unauth API rate limit (CLI exits 2 deliberately); offline/synthetic tests cover logic. Earlier live audit (v1) passed 57 issues / 55 closed_ack / 1 legacy / 1 pending.

## PR #11 reconciliation
- Main advanced to merge of #9 (1cfc36ff) and #10 (db075b69).
- PR #11 head 6afc5db655 (hardening preserved) is now reported "Able to merge"; checks 6/7 (4 success, 2 skipped, 1 pending). Not merged; wait for final pending check green.
- PR #38 remains open/unmerged.

## Not started / next
ABC-04 persistent communication service, ABC-05 runtime integration, ABC-06 ecosystem interoperability, ABC-07 independent verification, ABC-08 remaining batches. Spend £0.
