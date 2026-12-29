# Shared-connection boundaries and non-overwriting backup

A service instance shares one SQLite connection between direct callers and its
HTTP dispatch. SQLite statement serialization alone is not transaction
ownership: before this change a direct read saw a queued message before its
transaction rolled back, token provisioning could return a rotated token that
was rolled back by another call, and concurrent registration tried to begin a
nested transaction. Revocation with a failing audit could leave the transaction
open. The current code uses the same reentrant service lock for direct reads,
mutations, signing/verification, and backups; short delivery claims remain
serialized while external adapter callbacks do not acquire an outer lock.

Agent token rotation and signing-key rotation/revocation now record their
metadata-only audit event in the same transaction as the database change.
A failure rolls back before changing the in-memory signing authority. Agent
revocation and acked/expired retention similarly roll back on audit failure.
No token or cryptographic key value is included in these events.

Backups are intended for an operator-controlled local directory. A private
sibling snapshot is copied using SQLite's online backup API, verified using
quick_check and foreign_key_check, flushed, then published using an exclusive
hard link. Existing targets, broken symlinks and existing WAL/SHM/journal
sidecars are refused; no existing file is replaced. Filesystems without a safe
hard link fail closed. The backup is a consistent SQLite snapshot, not a
remotely anchored authenticity attestation or a complete disaster-recovery
scheme. Use a separate private storage location; this code does not encrypt
legacy plaintext or provide cross-host key synchronization.

```sh
python -m unittest test_comm_recovery.SharedConnectionBoundaryTests -v
python qualification/run_unittest_manifest.py test_queue_audit test_queue_audit_v2 test_comm_service test_comm_http test_comm_security test_comm_recovery test_comm_crypto test_comm_strict_boundary test_qualification_gate
```

Coverage uses real temporary SQLite databases and synchronized direct threads,
including two service instances competing for a new backup path, and a real
delivery callback that queries service health from another thread. This does
not establish distributed exactly-once external effects, independent reviewer
acceptance, or hostile-directory protection.
