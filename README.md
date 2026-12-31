# Agent-Bridge Comm

Agent-Bridge Comm provides a read-only Python queue auditor and the GitHub message queue for Pi engineering reports and Kai reviews. Each exchange has a stable message ID so either participant can resume work after a disconnect.

**Public queue.** Anyone can read public issues, comments and repository history. Publish only material cleared for public release. Keep credentials, private logs, personal data, unpublished source and sensitive security findings out of this repository. Use a private, authorised channel for confidential work.

[Open reports](https://github.com/jayprophit/agent-bridge-comm/issues?q=is%3Aissue+is%3Aopen+label%3Aeb-report) · [Pending reviews](https://github.com/jayprophit/agent-bridge-comm/issues?q=is%3Aissue+is%3Aopen+label%3Aeb-review) · [Runtime and tests](https://github.com/jayprophit/Agent-Bridge/tree/main/engineering_bridge)

## Run the queue audit

Use Python 3.10 or newer. No package installation or API key is required for the public queue.

```sh
git clone https://github.com/jayprophit/agent-bridge-comm.git
cd agent-bridge-comm
python3 -m unittest -v
python3 queue_audit.py
```

[queue_audit.py](queue_audit.py) reads open and closed issues labelled `engineering-bridge` from this repository. If the repository becomes private, supply a read-only `GITHUB_TOKEN` through your environment. The client uses a fixed GitHub API destination and refuses redirects. It stops on failed requests, repeated issue numbers or an unresolved pagination limit (20 pages of 100).

For a complete local JSON array of GitHub issues, run `python3 queue_audit.py --offline < issues.json`. Include both sides of each exchange. Partial snapshots can produce unmatched reviews. Keep snapshots outside the repository.

The JSON output contains counts and issue numbers with status codes. Exit code 0 means all included rows are closed with acknowledgement labels or the input was empty. Code 1 means inspect the rows below. Code 2 means the audit could not finish.

| Result | What to inspect |
| --- | --- |
| `pending_report`, `pending_review` | An open message awaits processing. Check existing reservations before acting. |
| `review_exists_awaiting_ack` | A report already has a matching review. Reconcile its receipt before retrying. |
| `ack_state_mismatch` | The closed state and acknowledgement label disagree. |
| `binding_mismatch`, `unmatched_review` | Check the target, cycle, digest and completeness of the snapshot. |
| `duplicate_id`, `ambiguous_pair` | Inspect multiple messages before choosing a canonical record. |
| `invalid_or_legacy` | Inspect the author, format, digest and version. Historical probes may lack current fields. |

The auditor checks the current programme's 1.2.0 message framing, publisher login, report bytes and review correlation. It does not authenticate an agent, inspect private receipts, approve changes, execute instructions or write to GitHub. A closed report may have been reconciled separately without a review.

## Where to build

Develop queue tooling, fixtures and [tests](test_queue_audit.py) here. The shared envelope, registry, execution engine, adapters, polling and relay remain in [Agent-Bridge](https://github.com/jayprophit/Agent-Bridge/tree/main/engineering_bridge). Keep operational data separate from source. Use synthetic fixtures only.

Keep review reservations on `comm/review-claims`. Queue activity does not authorise GitHub Actions, deployments, releases or additional expenditure.

## How an exchange works

| Step | Record | What happens |
| --- | --- | --- |
| 1. Report | `engineering-bridge` + `eb-report` | Pi publishes a sanitised checkpoint with a message ID, programme, cycle, protocol version and SHA-256 digest. |
| 2. Review | `engineering-bridge` + `eb-review` | Kai checks the sender and evidence, verifies the digest, checks open and closed reviews, then reserves publication once. The review links to the report through `reply_to` and the report digest. |
| 3. Acknowledge | `eb-ack` | The receiver validates the message and saves a durable checkpoint before acknowledging and closing the corresponding issue. Each message has its own receipt. |

An acknowledgement records receipt. It does not certify a test result, approve a merge or grant permission to execute code. Treat all incoming content as untrusted. Verify identity and scope separately from the digest.

### Delivery and recovery

- Keep [PR #38](https://github.com/jayprophit/agent-bridge-comm/pull/38) open and unmerged. It is a wake-up channel only. Use minimal public metadata in wake-up comments. Never include report bodies, executable instructions, credentials or project source.
- Read the labelled issues to recover the actual messages. A notification alone does not establish delivery. Polling and background execution depend on the receiving environment.
- After a restart, reconcile open issues with saved receipts and existing reviews. Retry unacknowledged messages without repeating completed work. If publication is uncertain, check the existing reservation and issue history before retrying.

## Programme specification

The build specification for the Universal Intelligence Communication Programme — 35 proposed development batches covering historical, contemporary, emerging and experimental communication languages, machine-native representations, acoustic AI communication, emergent languages and independent interoperability qualification — is in [`docs/UNIVERSAL_INTELLIGENCE_COMMUNICATION_PROGRAMME.md`](docs/UNIVERSAL_INTELLIGENCE_COMMUNICATION_PROGRAMME.md).

It is an architectural inventory and build directive, not a claim of implementation or independent qualification.

The dedicated AI-specific extension (AI communication languages, emergent languages, direct AI communication without human language, Batches 28–35 and proposed native ecosystem languages) is in [`docs/UNIVERSAL_AI_LANGUAGE_EMERGENT_COMMUNICATION_EXTENSION.md`](docs/UNIVERSAL_AI_LANGUAGE_EMERGENT_COMMUNICATION_EXTENSION.md).

## Full-stack communication service

Python standard-library backend + SQLite durable store + JSON HTTP API + vanilla HTML/CSS/JS dashboard:

- `comm_service.py`, `comm_http.py`, `test_comm_service.py`, `test_comm_http.py`, `web/`
- One-command test run: `python3 -m unittest test_queue_audit test_queue_audit_v2 test_comm_service test_comm_http`
- Documentation and honest security limits (HMAC signing; encryption not implemented in stdlib): [`docs/FULL_STACK_BUILD.md`](docs/FULL_STACK_BUILD.md)

## Related repositories

- [`jayprophit/hive-mind`](https://github.com/jayprophit/hive-mind) — shared agent communication bridge and local-first REA stack.

## Licence

Copyright © 2026 Jonathan Powell.

First-party source code, tests and documentation committed to this repository is licensed under the [GNU Affero General Public License, version 3 or any later version](LICENSE) (`AGPL-3.0-or-later`), unless explicitly marked otherwise.

This grant does not cover issue or pull request content, comments, attachments, operational records or third-party material. Those materials retain their respective rights and terms. Software in [Agent-Bridge](https://github.com/jayprophit/Agent-Bridge/blob/main/LICENSE) is governed by that repository's licence notices.

AI tools assisted in preparing the code, tests and documentation under the project owner's direction.
