# SPDX-License-Identifier: AGPL-3.0-or-later
import hashlib
import json
import unittest

from queue_audit import PROGRAMME, VERSION, NoRedirect, audit, collect, decode


def issue(n, kind, env, payload=""):
    body = json.dumps(env)
    if kind == "review":
        body = "```json\n" + body + "\n```"
    else:
        body += "\n\n" + payload
    return dict(number=n, state="open", user={"login": "jayprophit"},
                labels=[{"name": "engineering-bridge"}, {"name": "eb-" + kind}],
                body=f"<!-- eb-{kind}:{env['message_id']} -->\n" + body)


class AuditTests(unittest.TestCase):
    def setUp(self):
        payload = "Test only – line one\n\nline two\n"
        digest = hashlib.sha256(payload.encode()).hexdigest()
        mid = "gh-report-" + digest[:24]
        meta = dict(cycle_id="cycle-1", protocol_version=VERSION,
                    programme_id=PROGRAMME, report_sha256=digest)
        self.report = issue(1, "report", dict(meta, message_id=mid), payload)
        inner = json.dumps(dict(review_id="test-review", decision="approve", tasks=[]))
        self.review = issue(2, "review", dict(meta, message_id="test-review",
                                             reply_to=mid, body=inner))

    def test_order_independent_pair(self):
        result = audit([self.review, self.report])
        self.assertEqual(result["issues"], {1: "review_exists_awaiting_ack", 2: "pending_review"})
        self.assertNotIn("line one", json.dumps(result))

    def test_digest_includes_trailing_newline(self):
        self.report["body"] = self.report["body"].rstrip()
        self.assertEqual(audit([self.report])["issues"][1], "invalid_or_legacy")

    def test_wrong_cycle(self):
        self.review["body"] = self.review["body"].replace("cycle-1", "cycle-2")
        self.assertEqual(audit([self.review, self.report])["counts"], {"binding_mismatch": 2})

    def test_wrong_publisher(self):
        self.review["user"]["login"] = "other"
        self.assertEqual(audit([self.review])["issues"][2], "invalid_or_legacy")

    def test_wrong_protocol(self):
        self.report["body"] = self.report["body"].replace(VERSION, "unsupported")
        self.assertEqual(audit([self.report])["issues"][1], "invalid_or_legacy")

    def test_duplicate_message(self):
        self.assertEqual(audit([self.report, dict(self.report, number=3)])["counts"],
                         {"duplicate_id": 2})

    def test_multiple_replies(self):
        other = dict(self.review, number=3, body=self.review["body"].replace("test-review", "other"))
        self.assertEqual(audit([self.report, self.review, other])["counts"], {"ambiguous_pair": 3})

    def test_missing_report(self):
        self.assertEqual(audit([self.review])["issues"][2], "unmatched_review")

    def test_ack_labels(self):
        self.report["state"] = "closed"
        self.assertEqual(audit([self.report])["issues"][1], "ack_state_mismatch")
        self.report["labels"].append({"name": "eb-ack"})
        self.assertEqual(audit([self.report])["issues"][1], "closed_ack")

    def test_duplicate_json(self):
        with self.assertRaises(ValueError):
            decode('{"id":1,"id":2}')

    def test_pagination_excludes_pr(self):
        batch = [dict(number=i, pull_request={}) for i in range(2, 102)]
        self.assertEqual(collect(lambda p: batch if p == 1 else [self.report]), [self.report])

    def test_repeated_page(self):
        with self.assertRaises(ValueError):
            collect(lambda p: [dict(number=i) for i in range(1, 101)])

    def test_page_limit(self):
        with self.assertRaises(ValueError):
            collect(lambda p: [dict(number=p*100+i) for i in range(100)])

    def test_no_redirect(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.org"))
