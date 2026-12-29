# Strict wire boundary (candidate schema 4)

This is a compatible schema extension: existing rows are retained with
`signature_version=1`. For non-expiring messages, absent version still sends
v1 for compatibility. New expiring messages default to version 2; clients may
explicitly request `signature_version: 2` for non-expiring messages as well.
The v2 canonical HMAC adds **signature_version, message_id, expires_at and
key_id** to the existing sender/recipient/act/payload-digest/correlation/reply/
dedupe fields. Expiry is a finite JSON number, stored and signed as a float.
Old v1 expiry was not signed: signed historic expiring rows are retained but
cannot be verified/acknowledged as trusted traffic. Local unsigned operation
without configured keys is not cryptographically authenticated and must never
be used for external adapter delivery.

The replay identity now binds both message ID and dedupe key, all signed
metadata, expiry and signature version. Exact retries at capacity return their
existing status; conflicting identities or metadata never insert a second
message or disclose a conflicting sender's identifier. Expired rows do not
consume current queue capacity; exact retries may return a historical status,
which is not acceptance or proof of successful delivery.

The HTTP route enforces read scope before getting an individual message;
read_all supports cross-identity reads. It rejects duplicate/nonfinite JSON,
typed-field violations and ambiguous Content-Length. HTTP handlers serialise
access to the shared SQLite connection. The send endpoint preserves expiry and
version. Ack revalidates payload, signature/revocation and expiry before
altering a nonterminal message. Signed v2 acknowledgements require the exact
current signature in `expected_signature`, fencing a row replacement between
reader verification and ACK. An already committed acknowledgement remains
an idempotent historical receipt; it does not grant execution or acceptance.
Expired dead letters cannot be requeued.

Qualification: nine new regression tests cover strict JSON, scope isolation,
metadata replay, queue capacity, v2 authentication and downgrade/tampering,
finite expiry, revocation and expired dead letters. Live HTTPS qualification
now requires seven additional checks including persistence of v2 across restart.
Development evidence is not independent acceptance of all ABC requirements.
No operational message queues were accessed.
