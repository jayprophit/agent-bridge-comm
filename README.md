# Agent-Bridge Comm

Agent-Bridge Comm is the GitHub message queue for Pi engineering reports and Kai reviews. Each exchange has a stable message ID so either participant can resume work after a disconnect.

**Public queue.** Anyone can read public issues, comments and repository history. Publish only material cleared for public release. Keep credentials, private logs, personal data, unpublished source and sensitive security findings out of this repository. Use a private, authorised channel for confidential work.

[Open reports](https://github.com/jayprophit/agent-bridge-comm/issues?q=is%3Aissue+is%3Aopen+label%3Aeb-report) · [Pending reviews](https://github.com/jayprophit/agent-bridge-comm/issues?q=is%3Aissue+is%3Aopen+label%3Aeb-review) · [Runtime and tests](https://github.com/jayprophit/Agent-Bridge/tree/main/engineering_bridge)

## Where to build

Develop the communication core, protocol adapters, polling, relay and recovery code in [Agent-Bridge](https://github.com/jayprophit/Agent-Bridge). Submit implementation changes and run tests there. There is nothing to install from this queue repository.

This repository holds coordination documentation, labelled issues and minimal review reservation records on `comm/review-claims`. Keep project source, GitHub Actions, deployments and releases out of this repository. Queue activity does not authorise expenditure.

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

## Licence

Copyright © 2026 Jonathan Powell.

First-party documentation committed to this repository is licensed under the [GNU Affero General Public License, version 3 or any later version](LICENSE) (`AGPL-3.0-or-later`), unless explicitly marked otherwise.

This grant does not cover issue or pull request content, comments, attachments, operational records or third-party material. Those materials retain their respective rights and terms. Software in [Agent-Bridge](https://github.com/jayprophit/Agent-Bridge/blob/main/LICENSE) is governed by that repository's licence notices.

AI tools assisted in preparing this documentation under the project owner's direction.
