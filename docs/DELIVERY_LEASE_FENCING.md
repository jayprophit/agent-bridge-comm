# Delivery claim generation and stale callback fencing (schema 5 candidate)

Each SQLite delivery claim now receives a fresh random `lease_id`, independent
of the worker label. The unique lease token and nonexpired deadline are checked
again immediately before dispatch and in the completion update. A stale success
or failure callback cannot transition a replacement lease, change its attempts,
or count as a delivered/failed message. Fence loss is auditable separately from
a committed delivery outcome. The callback's mutable message object is never
used for attempt accounting.

An acknowledgement clears all delivery lease fields, and a late callback cannot
reverse it. Abandoned leases are recovered transactionally; an already expired
message is marked dead rather than requeued. Finite positive lease durations and
finite recovery timestamps are required. Unreadable rows fail their own claim
without aborting subsequent queued messages; untrusted adapter exception details
are not persisted. The internal lease token is not exposed by HTTP read routes.

This is an additive migration. Existing queued/historical rows are preserved;
prior active claims without tokens retain their status until lease expiry and
normal recovery. Stop old delivery workers before deploying a migrated database:
mixed pre-schema-5 workers cannot enforce the new fence. Back up the database
and review unresolved delivering rows before any production upgrade. No real
operational migration has been run.

The guarantee is scoped to durable service state and metrics. External adapters
must provide their own exact idempotency/reconciliation; a callback that crossed
an external side-effect boundary before its lease expired may still have had
an effect. Transport delivery is never proof of task execution or acceptance.

Seven regression tests exercise same-worker-label reclaim races on two SQLite
connections, stale success/failure, lost lease, concurrent ACK, corrupt rows,
callback mutation, expiry and finite inputs. All callbacks and messages are
synthetic. Live HTTPS qualification adds schema-5 and lease-clear checks.
