# Local execution claim generations (schema 6 candidate)

This extends the separately fenced delivery state, not the transport's
authority over downstream work. A local execution key is immutably bound to the
original message ID. A conflicting key/message returns a conflict without
reusing its receipt. Every claim receives a unique token and bounded finite
lease. Start and finish check the exact token and nonexpired current generation
within the same SQLite transaction as the audit update.

Expired claims are explicitly reconciled to uncertain. An explicit operator
resolution must match the uncertain claim. Retry preserves the original key,
message and historical generation in a `retry_ready` record; the next claim
increments generation and returns a new token. Stale workers and stale operator
resolutions cannot complete the replacement generation. This is a local state
fence, not exactly-once external effects or a new execution adapter.

Existing trusted same-instance first-generation callers can use the historical
shorthand without a token (a bounded local cache of the exact first claim).
Reissued claims, other instances and evicted cache entries must pass explicit
claim tokens. The legacy retry shorthand must be updated:

```python
claim = service.claim_execution("local-work-key", "message-id")
if claim["claimed"]:
    service.start_execution("local-work-key", claim_id=claim["claim_id"])
    # Synthetic/approved local work; external side effects need their own reconciliation.
    service.finish_execution("local-work-key", claim_id=claim["claim_id"])
```

An evidence record cannot pass before the current execution is completed.
Record acceptance with the expected claim ID; its generation and token binding
are persisted and current-generation matching is reported by the read method.
Pending or historical records do not silently pass the next generation. The
local reviewer label is not authenticated independent reviewer sign-off.

The additive schema migration retains existing v5 execution and evidence rows.
Historical acceptance records without generation/claim binding are retained but
reported as not current-generation matched. New terminal evidence cannot be
recorded as passing/failing without a bound claim. Active legacy rows cannot be
started/finished by a worker without a claim token; they remain until expiry
and explicit reconciliation. Stop older software before migrating; mixed
pre-v6 workers cannot enforce the new local fence. No production upgrade run.

Eight new regression cases cover exact binding, separate connections, expiry,
operator stale resolution, retry ABA, pre-completion/stale evidence, finite
inputs and v5 migration. Internal callbacks, execution keys and evidence are
synthetic. The service still has no production execution wiring or independent
functional acceptance qualification.
