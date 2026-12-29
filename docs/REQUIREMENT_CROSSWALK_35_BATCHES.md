# Requirement Crosswalk — 35 Communication Batches

Requirement IDs `ABCOMM-REQ-B01` … `ABCOMM-REQ-B35`. Machine-readable source: `requirements/programme_crosswalk.json`. Statuses are conservative; documentation/registration/simulation is never completion.

## Progress indicators (computed from the JSON flags)

| Dimension | Coverage |
|---|---:|
| specified | 100.0% |
| mapped | 100.0% |
| implemented | 45.7% |
| connected | 2.9% |
| integrated | 11.4% |
| simulated | 2.9% |
| tested | 51.4% |
| security_qualified | 0.0% |
| independently_verified | 0.0% |
| functionally_accepted | 0.0% |

## Batch mapping

| Req ID | Batch | Title | Owner repo | Source / interface | Status | Tests | Acceptance criteria |
|---|---|---|---|---|---|---|---|
| ABCOMM-REQ-B01 | B01 | Existing infrastructure qualification | jayprophit/agent-bridge-comm (jayprophit/Agent-Bridge consumer) | engineering_bridge/* (Agent-Bridge); queue_audit.py (comm) | partial_existing | yes | Tests + live audit pass; no independent verification |
| ABCOMM-REQ-B02 | B02 | Universal communication core | jayprophit/Agent-Bridge | engineering_bridge/comm_envelope.py (PR #9) | implemented_local_tested | yes | Envelope roundtrip/replay/digest tests |
| ABCOMM-REQ-B03 | B03 | Persistence and reliability | jayprophit/Agent-Bridge | engineering_bridge/store.py, engine.py | partial_existing | yes | Existing tests green |
| ABCOMM-REQ-B04 | B04 | Security and governance | jayprophit/Agent-Bridge | engineering_bridge/security.py, prepublish.py, relay_adapter.py | partial_existing | yes | Existing tests + hygiene gate |
| ABCOMM-REQ-B05 | B05 | Transport adapters | jayprophit/Agent-Bridge | engineering_bridge/adapters.py, relay_adapter.py, github_queue.py, clipboard_bridge.py | partial_existing | yes | Existing tests green |
| ABCOMM-REQ-B06 | B06 | Deployment modes | jayprophit/agent-bridge-comm/jayprophit/Agent-Bridge | none | blocked | no | Owner-supplied free host credential |
| ABCOMM-REQ-B07 | B07 | Project integration: Genesis | jayprophit/agent-bridge-comm | batches.json project map | proposed | no | Audit + integration tests |
| ABCOMM-REQ-B08 | B08 | Project integration: Aetherius ONE | jayprophit/agent-bridge-comm | Aetherius_One PR #3 branch | partial_unmerged | yes | 27 tests reported; 14 migration mismatches pending |
| ABCOMM-REQ-B09 | B09 | Project integration: Aetherius OS | jayprophit/agent-bridge-comm | batches.json project map | proposed | no | Audit + integration tests |
| ABCOMM-REQ-B10 | B10 | Project integration: Ergynth | jayprophit/agent-bridge-comm | batches.json project map | proposed | no | Audit + integration tests |
| ABCOMM-REQ-B11 | B11 | Project integration: Hive Mind | jayprophit/agent-bridge-comm | hive-mind-rea-template PR #1 | partial_unmerged | yes | 10 tests; CI passed on PR |
| ABCOMM-REQ-B12 | B12 | Project integration: MAT | jayprophit/agent-bridge-comm | batches.json project map | proposed | no | Audit + integration tests |
| ABCOMM-REQ-B13 | B13 | SDK and external interface | jayprophit/agent-bridge-comm | docs spec only | proposed | no | SDK contract + tests |
| ABCOMM-REQ-B14 | B14 | Performance and scalability | jayprophit/Agent-Bridge | existing CI timings only | proposed | no | Reproducible benchmark evidence |
| ABCOMM-REQ-B15 | B15 | Operational qualification | jayprophit/agent-bridge-comm | docs spec only | proposed | no | Operational acceptance evidence |
| ABCOMM-REQ-B16 | B16 | Historical communication and knowledge languages | jayprophit/agent-bridge-comm | comm_registry.py (PR #10) | registered_only | yes | Adapters/interpreters where justified |
| ABCOMM-REQ-B17 | B17 | Universal language and representation registry | jayprophit/Agent-Bridge | engineering_bridge/comm_registry.py, lifecycle_ledger.py (PR #10) | implemented_local_tested | yes | Registry validation/evidence tests |
| ABCOMM-REQ-B18 | B18 | Machine-native and neural communication | jayprophit/Agent-Bridge | engineering_bridge/comm_machine.py (PR #11) | partial_implemented_local_tested | yes | Descriptor compatibility/digest tests |
| ABCOMM-REQ-B19 | B19 | Semantic and cognitive communication | jayprophit/Agent-Bridge | engineering_bridge/comm_acts.py (PR #11) | partial_implemented_local_tested | yes | Act/transition/authority tests |
| ABCOMM-REQ-B20 | B20 | Multimodal and accessible communication | jayprophit/agent-bridge-comm | comm_registry.py entries only | registered_only | no | Modality codecs/accessibility conversion |
| ABCOMM-REQ-B21 | B21 | Biological and neuromorphic communication | jayprophit/agent-bridge-comm | comm_registry.py entries only | registered_only | no | Qualified computational interfaces |
| ABCOMM-REQ-B22 | B22 | Alternative computing communication | jayprophit/Agent-Bridge | engineering_bridge/comm_translation.py (PR #11) | partial_implemented_local_tested | yes | Radix/ternary tests |
| ABCOMM-REQ-B23 | B23 | Universal translation and interoperability | jayprophit/Agent-Bridge | engineering_bridge/comm_translation.py (PR #11) | partial_implemented_local_tested | yes | Loss report/conversion tests |
| ABCOMM-REQ-B24 | B24 | Distributed and emergent AI languages | jayprophit/agent-bridge-comm | comm_registry.py entries only | registered_only | no | Controlled experiments/benchmarks |
| ABCOMM-REQ-B25 | B25 | Future communication research | jayprophit/agent-bridge-comm | docs + workspace research sources | registered_only | no | Evidence register maintained |
| ABCOMM-REQ-B26 | B26 | Cross-project communication integration | jayprophit/agent-bridge-comm | batches.json project map; ownership matrix | proposed | no | End-to-end integration evidence |
| ABCOMM-REQ-B27 | B27 | Independent interoperability qualification | jayprophit/agent-bridge-comm | none | not_started | no | Clean-runner cross-architecture evidence |
| ABCOMM-REQ-B28 | B28 | AI-specific communication languages | jayprophit/agent-bridge-comm | comm_registry.py; docs extension | registered_only | yes | Adapters where qualified |
| ABCOMM-REQ-B29 | B29 | Acoustic AI communication | jayprophit/Agent-Bridge | engineering_bridge/acoustic_codec.py (PR #11) | simulation_only | yes | Simulation/corruption/consent tests |
| ABCOMM-REQ-B30 | B30 | Emergent AI languages | jayprophit/agent-bridge-comm | none | proposed | no | Controlled experiments, interpretability, audit |
| ABCOMM-REQ-B31 | B31 | Direct machine intelligence communication | jayprophit/Agent-Bridge | engineering_bridge/comm_machine.py (PR #11) | partial_implemented_local_tested | yes | Descriptor/digest tests |
| ABCOMM-REQ-B32 | B32 | Universal AI language translator | jayprophit/Agent-Bridge | engineering_bridge/comm_translation.py (PR #11) | partial_implemented_local_tested | yes | Conversion/loss tests |
| ABCOMM-REQ-B33 | B33 | Adaptive communication selection | jayprophit/Agent-Bridge | engineering_bridge/comm_negotiation.py (PR #11) | implemented_local_tested | yes | Negotiation/filter/fallback tests |
| ABCOMM-REQ-B34 | B34 | AI language discovery and evolution | jayprophit/agent-bridge-comm | docs + lifecycle_ledger.py (PR #10) | registered_only | no | Discovery + experimental language sandbox |
| ABCOMM-REQ-B35 | B35 | Universal interoperability qualification | jayprophit/agent-bridge-comm | none | not_started | no | Independent comparative benchmarks |

## Notes
- B07–B12 are project integrations mapped as Genesis, Aetherius ONE, Aetherius OS, Ergynth, Hive Mind and MAT (titles provisional pending confirmation against original programme registry).
- B13–B15 cover SDK/external, performance, and operational qualification.
- Flags: security_qualified, independently_verified, functionally_accepted are 0/35 — no independent acceptance exists yet.
- Acoustic (B29) is simulation only; hardware qualification requires explicit owner consent and microphone/speaker access.
- Agent-Bridge PR #9/#10/#11 branches are not yet merged; 'tested' means local or CI tests on the branch, not merged runtime.


## Scoped qualification addendum (29 December, 19:52 UTC snapshot)

The original 35-row crosswalk above is preserved as a broad-requirement baseline,
not a current per-mechanism inventory. See
[scoped_qualification_overlay.v1.json](../requirements/scoped_qualification_overlay.v1.json)
for exact current evidence: merged signed-wire v2, candidate bounded pages,
delivery and execution claim fences, and the paired Bridge transport/review
qualification. Each entry states whether merged/postmerge-tested, hosted
candidate, stacked candidate or targeted-only and pins its evidence where
available. These checks qualify specific mechanisms, not every item in the
corresponding batch; counts overlap across candidates and must not be summed.

The addendum deliberately does not promote the 35 broad flags: a local
loopback Bridge/Comm test is not full cross-project interoperability; bounded
responses are not a throughput benchmark; synthetic reviewer cycles and
hosted CI do not establish independent acceptance or production deployment.
The missing project adapters and operational qualification remain separately
tracked. Reconcile the exact overlay on later merges rather than re-labeling
the historical table. The overlay test verifies the unchanged baseline digest,
valid scoped IDs and the absence of independent/functionally accepted claims.
