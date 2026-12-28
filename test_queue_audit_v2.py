import hashlib, hmac, json, unittest
from queue_audit import (PROGRAMME, VERSION, AuditConfig, audit, collect,
                         hmac_verifier)

def issue(n, kind, env, payload="", login="jayprophit", state="open", ack=False):
    body = env if kind == "raw" else json.dumps(env)
    if kind == "review":
        body = "```json\n" + body + "\n```"
    elif kind == "report":
        body += "\n\n" + payload
    labels = [{"name": "engineering-bridge"}, {"name": "eb-" + kind}]
    if ack: labels.append({"name": "eb-ack"})
    return dict(number=n, state=state, user={"login": login}, labels=labels,
                body="<!-- eb-%s:%s -->\n" % (kind, env["message_id"]) + body)

def report_and_review(meta_over=None, review_env_over=None, digest_field=False):
    payload = "payload\n"
    d = hashlib.sha256(payload.encode()).hexdigest()
    mid = "gh-report-" + d[:24]
    meta = dict(cycle_id="cycle-1", protocol_version=VERSION,
                programme_id=PROGRAMME, report_sha256=d)
    if meta_over: meta.update(meta_over)
    rep = issue(1, "report", dict(meta, message_id=mid), payload, ack=True, state="closed")
    inner = json.dumps(dict(review_id="test-review", decision="approve", tasks=[]))
    renv = dict(meta, message_id="test-review", reply_to=mid, body=inner)
    if review_env_over: renv.update(review_env_over)
    rev = issue(2, "review", renv)
    return rep, rev

class V2Tests(unittest.TestCase):
    def test_default_compat_and_health_fields(self):
        rep, rev = report_and_review()
        r = audit([rep, rev])
        self.assertEqual(r["issues"], {1: "closed_ack", 2: "pending_review"})
        self.assertIn("queue_health", r); self.assertIn("delivery_health", r)
        self.assertFalse(r["delivery_health"]["ok"])
        self.assertEqual(r["delivery_health"]["pending"], 1)
        rev_closed = dict(rev, state="closed", labels=rev["labels"] + [{"name": "eb-ack"}])
        r2 = audit([rep, rev_closed])
        self.assertTrue(r2["queue_health"]["ok"]); self.assertTrue(r2["delivery_health"]["ok"])

    def test_empty_queue_not_successful_queue_health(self):
        r = audit([])
        self.assertFalse(r["queue_health"]["ok"])
        self.assertTrue(r["queue_health"]["empty"])

    def test_config_validation(self):
        for bad in (dict(repo="bad repo"), dict(programmes=()), dict(protocol_versions=()),
                    dict(max_pages=0), dict(page_size=101), dict(allow_scoped_ids="yes")):
            with self.assertRaises(ValueError):
                AuditConfig(**bad).validate()

    def test_multi_programme_and_protocol_version(self):
        rep, rev = report_and_review(meta_over={"programme_id": "prg-other",
                                                 "protocol_version": "1.3.0"})
        base = audit([rep, rev])
        self.assertEqual(base["issues"], {1: "invalid_or_legacy", 2: "invalid_or_legacy"})
        cfg = AuditConfig(programmes=("prg-other",), protocol_versions=("1.3.0",))
        r = audit([rep, rev], cfg)
        self.assertEqual(r["issues"], {1: "closed_ack", 2: "pending_review"})

    def test_require_review_digest(self):
        payload = "payload\n"; d = hashlib.sha256(payload.encode()).hexdigest()
        mid = "gh-report-" + d[:24]
        meta = dict(cycle_id="cycle-1", protocol_version=VERSION,
                    programme_id=PROGRAMME, report_sha256=d)
        rep = issue(1, "report", dict(meta, message_id=mid), payload, ack=True, state="closed")
        inner = json.dumps(dict(review_id="test-review", decision="approve", tasks=[]))
        env = dict(meta, message_id="test-review", reply_to=mid, body=inner)
        rev = issue(2, "review", env)
        cfg = AuditConfig(require_review_digest=True)
        self.assertEqual(audit([rep, rev], cfg)["issues"][2], "invalid_or_legacy")
        env2 = dict(env, review_sha256=hashlib.sha256(inner.encode()).hexdigest())
        rev2 = issue(2, "review", env2)
        r = audit([rep, rev2], cfg)
        self.assertEqual(r["issues"][2], "pending_review")

    def test_scoped_ids(self):
        payload = "payload\n"; d = hashlib.sha256(payload.encode()).hexdigest()
        mid = "gh-report-" + hashlib.sha256((PROGRAMME+"|jayprophit|cycle-1|"+d).encode()).hexdigest()[:24]
        env = dict(cycle_id="cycle-1", protocol_version=VERSION, programme_id=PROGRAMME,
                   report_sha256=d, message_id=mid)
        rep = issue(1, "report", env, payload, state="closed", ack=True)
        cfg = AuditConfig(allow_scoped_ids=True)
        r = audit([rep], cfg)
        self.assertEqual(r["issues"][1], "closed_ack")
        # legacy id rejected in scoped mode
        legacy = issue(1, "report", dict(env, message_id="gh-report-"+d[:24]), payload,
                       state="closed", ack=True)
        self.assertEqual(audit([legacy], cfg)["issues"][1], "invalid_or_legacy")

    def test_hmac_signature_required_and_bad_rejected(self):
        payload = "payload\n"; d = hashlib.sha256(payload.encode()).hexdigest()
        mid = "gh-report-" + d[:24]
        env = dict(cycle_id="cycle-1", protocol_version=VERSION, programme_id=PROGRAMME,
                   report_sha256=d, message_id=mid)
        sig = hmac.new(b"secret", json.dumps(env, sort_keys=True, separators=(",", ":"),
                                             ensure_ascii=False).encode(), hashlib.sha256).hexdigest()
        rep = issue(1, "report", dict(env, signature=sig), payload, state="closed", ack=True)
        verifier = hmac_verifier("secret")
        cfg = AuditConfig(require_signature=True)
        self.assertEqual(audit([rep], cfg, verifier)["issues"][1], "closed_ack")
        self.assertEqual(audit([rep], cfg, hmac_verifier("wrong"))["issues"][1], "invalid_or_legacy")
        unsigned = issue(1, "report", env, payload, state="closed", ack=True)
        self.assertEqual(audit([unsigned], cfg, verifier)["issues"][1], "invalid_or_legacy")

    def test_collect_checkpoint_and_config_max_pages(self):
        ckpt = {}
        batch = [dict(number=i) for i in range(1, 101)]
        # two pages: first 100 items, second empty; page_size 100
        got = collect(lambda p: batch if p == 1 else [], start_page=1, checkpoint=ckpt)
        self.assertEqual(len(got), 100)
        self.assertEqual(ckpt["next_page"], 2)
        cfg = AuditConfig(max_pages=1)
        with self.assertRaises(ValueError):
            collect(lambda p: [dict(number=p*100+i) for i in range(100)], configuration=cfg)

    def test_publisher_allowlist_config(self):
        rep, rev = report_and_review()
        rep["user"]["login"] = "agent2"
        cfg = AuditConfig(authorised_publishers=("jayprophit", "agent2"))
        self.assertEqual(audit([rep, rev], cfg)["issues"][1], "closed_ack")

if __name__ == "__main__":
    unittest.main()
