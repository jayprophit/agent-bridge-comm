# Bounded, fair inbox sweeps

The opt-in read-only endpoint `GET /api/inbox-page?recipient=IDENTITY&limit=20`
retains the existing scoped read authorization. It returns at most 20 rows and
at most 1,500,000 JSON response bytes, excluding internal encrypted storage
envelopes. The legacy `/api/inbox` remains unchanged for compatibility; use the
bounded endpoint for unattended polling.

The first page freezes a recipient-specific highwater (`through_sequence`).
Subsequent requests pass the returned `next_sequence` as `after_sequence` and the
same `through_sequence`. Every returned sequence is strictly increasing. New
arrivals above the highwater are deferred to the next sweep. Once `has_more` is
false, restart from zero; this revisits older held/unacknowledged messages and
prevents an endless stream of new rows from starving prior retries.
Acknowledged, expired and other-recipient rows are excluded. Pagination is
read-only, not a delivery, claim, acceptance or an acknowledgement.

A corrupt/unreadable or individually oversize legacy row becomes a
sequence-only marker `{"sequence": N, "unreadable": true}`. It is not changed,
deleted, decrypted into an error message or acknowledged; a later page can
still reach legitimate messages. The caller must treat the marker as held and
revisit on a later sweep. The independent signed-message verification and exact
ACK boundary remain required for all normal messages.

The direct message read route now checks the stored sender/recipient ACL before
decoding the payload, preserving 403 for an inaccessible row. No unauthorized
decode is attempted. Repeated query parameters, blank/noninteger values,
out-of-range cursor values and unknown paging parameters are rejected.

The tests exercise fixed highwater, byte-bound progress under large Unicode
payloads, scope, unreadable rows, expiry and acknowledged rows, and unauthorized
direct reads. Real HTTPS qualification adds three required paging checks.
This is not production scheduling/availability or independent acceptance of
all communication requirements.
