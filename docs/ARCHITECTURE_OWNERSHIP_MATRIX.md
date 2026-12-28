# Cross-Repository Architecture Ownership Matrix

Date: 2026-12-28 · Status: proposed ownership decision record (no code relocation performed)

Agent-Bridge and Agent-Bridge-Comm are independent cooperating projects, not competing implementations.

- **Agent-Bridge** owns secure interoperability, execution, capability routing, authority enforcement, runtime adapters, polling/relay client behaviour and verification.
- **Agent-Bridge-Comm** owns the universal communication architecture: requirements, registries, contracts, languages, message formats/delivery semantics, translation/negotiation specifications, communication lifecycle management and queue/audit tooling.

## Decision rules

1. Do not relocate PR #11 implementations until a dependency map, existing-equivalent check and integration tests exist in both repositories.
2. Agent-Bridge-Comm must never import or depend on Agent-Bridge code for standalone operation; scripts use the Python standard library only and run independently.
3. Agent-Bridge may consume Agent-Bridge-Comm contracts through a **versioned interface** (contract name + semantic version + compatibility tests).
4. No circular dependencies: comm documents/contracts -> Agent-Bridge consumes; runtime events may be reported back to comm only through transport adapters.
5. Third-party apps, models, robots, servers and devices must work without Genesis, Aetherius OS or any other ecosystem project.

## Domain ownership

| Capability domain | Canonical owner | Current implementation location | Interface / contract | Notes |
|---|---|---|---|---|
| 35-batch programme requirements & crosswalk | Agent-Bridge-Comm | `docs/`, `requirements/programme_crosswalk.json` | `ABCOMM-REQ-Bxx` | This record + crosswalk |
| Universal communication registry & evidence classes | Agent-Bridge-Comm (design) / Agent-Bridge PR #10 (code) | `engineering_bridge/comm_registry.py` | `CommunicationRegistry` v1.0 | Migration to comm repo deferred pending contract/integration tests |
| Capability lifecycle ladder | Agent-Bridge-Comm (design) / Agent-Bridge PR #10 (code) | `engineering_bridge/lifecycle_ledger.py` | stage names + prerequisite map | Same migration constraint |
| Universal envelope v1.0 | Agent-Bridge-Comm (target) | Agent-Bridge PR #9 `comm_envelope.py` | Envelope v1.0 JSON contract, legacy 1.2.0 adapter | PR #9 CI all green; not merged |
| Speech-act semantics (42 acts) | Agent-Bridge-Comm (target) | Agent-Bridge PR #11 `comm_acts.py` | act names, authority requirements, transitions | Not wired into runtime |
| Translation & loss reporting | Agent-Bridge-Comm (target) | Agent-Bridge PR #11 `comm_translation.py` | ConversionResult + 11-field loss report | Core formats only |
| Adaptive channel negotiation | Agent-Bridge-Comm (target) | Agent-Bridge PR #11 `comm_negotiation.py` | ChannelCandidate / Requirements / negotiate() | Not live-integrated |
| Machine-native descriptors | Agent-Bridge-Comm (target) | Agent-Bridge PR #11 `comm_machine.py` | Descriptor + compatibility rules | Metadata/digest only; no tensor transport |
| Acoustic communication | Agent-Bridge-Comm (target) | Agent-Bridge PR #11 `acoustic_codec.py` | Symbolic tone codec (simulation) | No hardware/interoperability qualification |
| GitHub report/review queue & auditor | Agent-Bridge-Comm | `queue_audit.py`, `test_queue_audit.py` | Read-only CLI + issue labels/markers | PR #38 wake-up channel stays open/unmerged |
| Runtime adapters, execution engine, security/authority enforcement | Agent-Bridge | `engineering_bridge/` | Adapter API / engine API | Consumes comm contracts |
| Delivery gateway (future private/encrypted, websocket/SSE/webhook, inbox/outbox) | Agent-Bridge-Comm (contracts) + deployment provider | Not built | Planned `ABCOMM-REQ-B01/B05/B06` | Requires owner-supplied free host credential for relay mode |
| Project integrations (Genesis, Hive Mind, Aetherius ONE/OS, Ergynth, MAT) | Each project implementation; comm for contracts | Separate repos/PRs | Versioned comm contract | Hive Mind PR #1, Aetherius ONE PR #3 unmerged |

## PR reconciliation (evidence at this checkpoint)

| PR | Repo | Head | CI evidence | Merge state |
|---|---|---|---|---|
| #9 B02 envelope | Agent-Bridge | `e8a12c11` | fast gate ✅, engineering_bridge suite ✅, full repository suite ✅, GitGuardian ✅ | open; mergeable; not merged |
| #10 B17 registry/lifecycle | Agent-Bridge | `0b1a8ea6` | fast gate ✅, engineering_bridge suite ✅, full repository suite ✅, GitGuardian ✅ | open; mergeable; not merged |
| #11 expansion core | Agent-Bridge | `6afc5db6` | engineering_bridge suite ✅, GitGuardian ✅; fast gate + full repository suite in progress | open; do not merge until all green |
| #38 wake-up channel | agent-bridge-comm | `9f52f980` | intentionally open | **must remain open/unmerged** |

Note: PR #11's branch contains an additional hardening commit `6afc5db6` (strict descriptor booleans, finite channel inputs, duplicate-key/NaN JSON rejection, uncapped score normalisation) not authored in the current session; it was inspected before any further edits and must be preserved.

## ABC findings disposition (queue_audit.py)

The read-only security boundary of `queue_audit.py` is preserved. Remediation status is honest: items marked **designed only** require the queue auditor v2 change or a separate authorised delivery service and were not claimed complete.

| Finding | Limitation | Remediation | Status |
|---|---|---|---|
| ABC-F001 | Hardcoded repo | `--repo owner/name` allowlisted configuration | designed only |
| ABC-F002 | Hardcoded programme | Multi-programme allowlist + `ABCOMM-REQ` scoping | designed only |
| ABC-F003 | Single protocol version | Supported-version list + version-negotiation report | designed only |
| ABC-F004 | GitHub username identity | Cryptographic agent identity contract (detached signature verification) in comm contract; auditor remains read-only verifier | designed only |
| ABC-F005 | 20-page cap | Configurable pagination + incremental checkpoint cursor | designed only |
| ABC-F006 | Read-only only | Separate authorised delivery/ack service contract; auditor remains read-only | designed only |
| ABC-F007 | Public queue | Private transport/classification enforcement via delivery service; queue remains fallback | designed only |
| ABC-F008 | Digest without sender signature | Signed envelope contract + replay protection | designed only (replay exists in PR #9 envelope slice) |
| ABC-F009 | No independent receipt verification | Verifiable receipt references contract | designed only |
| ABC-F010 | Empty queue success ambiguity | Separate `queue_health` and `delivery_health` output indicators | designed only |
| ABC-F011 | Content-only report ID | Programme+sender+cycle scoped identity mode alongside legacy IDs | designed only |
| ABC-F012 | Review body not digest-bound | Optional mandatory review payload digest/signature check (strict mode) alongside legacy | designed only |

No finding is marked fixed merely because it is designed or documented.
