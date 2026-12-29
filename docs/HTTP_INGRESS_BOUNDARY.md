# Bounded HTTP/TLS ingress (scoped qualification)

This change concerns the real stdlib server entry point, not delivery,
execution generation, production TLS deployment or the broader immutable
35-batch requirements registry. It supports ABCOMM-REQ-B04 security and
governance with scoped regression evidence only.

## Confirmed baseline defects

A local disposable TCP service at the previous main accepted ambiguous
duplicate Authorization headers, duplicate recipient parameters, oversized
query-field sets and absolute-form request targets as successful HTTP 200
requests. An idle raw TCP peer connecting to the TLS listening socket also
blocked an independent verified TLS client's handshake: the old listener
performed TLS handshake synchronously in accept. No external target was used.

## Boundary

* The default server admits at most 32 concurrent connections, with a
  64-socket kernel listen backlog. The operator may set
  `--max-connections` (1–256). At saturation new sockets are closed before
  parsing or TLS; clients must treat this as an unavailable/uncertain
  transport, not as a submitted or accepted message.
* `--request-deadline` defaults to 15 seconds (positive, at most 120).
  It is an absolute network deadline as well as socket I/O timeout, not an
  application transaction cancellation or promise that an accepted message
  was rolled back. Workers are bounded and drained before service close.
* TLS handshake takes place only after worker admission. The listening
  socket stays plain, and the configured server context uses TLS >=1.2.
  Existing certificate/hostname verification in clients remains required.
* Only origin-form request targets are routed; targets over 4096 characters,
  fragments, ambiguous duplicate fields/headers, excessive query fields
  (max 8), invalid body framing, GET bodies and malformed bearer values are
  rejected before service mutation. Valid legacy single recipient queries,
  v2 exact-ack API, and blank-field parsing for bounded inbox pagination are
  retained. API shared bearer credentials must be visible ASCII.
* A bounded network worker pool does not solve every resource exhaustion
  scenario, distributed attacks, malicious authenticated workloads,
  application locking, or production observability. Apply perimeter controls
  and qualify actual deployment separately.

## Qualification

The existing explicitly selected `test_comm_http` manifest now exercises
six additional real-loopback test methods: ambiguous targets/headers,
framing before mutation, saturated connection rejection and slot recovery,
slow-body absolute deadline, concurrent independent verified TLS handshake,
and invalid budget configuration. The TLS fixture uses the same local
OpenSSL dependency as the live qualification workflow. It creates and
discards a local self-signed test certificate. The tests are not production
load, public network or separate independent acceptance evidence.

Existing queued/paged delivery PRs change adjacent HTTP routing; retain their
routing/access checks and this ingress boundary together, then re-run the
full manifest + live qualification on the exact integrated tree. Do not
replace current-main security changes with a stale version.
