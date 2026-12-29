"""Keep scoped evidence separate from broad programme acceptance flags."""
import hashlib
import json
from pathlib import Path
import re
import unittest

ROOT=Path(__file__).parent
HEX=re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
SHA256=re.compile(r"[0-9a-f]{64}")

class ScopeOverlay(unittest.TestCase):
    def test_overlay_binds_unchanged_registry_and_does_not_promote_scope(self):
        raw=(ROOT/"requirements/programme_crosswalk.json").read_bytes()
        canonical=json.loads(raw)
        overlay=json.loads((ROOT/"requirements/scoped_qualification_overlay.v1.json").read_bytes())
        self.assertEqual(overlay["base_crosswalk_sha256"],hashlib.sha256(raw).hexdigest())
        self.assertTrue(overlay["broad_flags_unchanged"])
        ids={row["requirement_id"] for row in canonical["batches"]}
        self.assertEqual(len(ids),35)
        self.assertEqual(len({(r["repo"],r["pr"]) for r in overlay["records"]}),len(overlay["records"]))
        for row in overlay["records"]:
            self.assertTrue(set(row["scope_ids"]) <= ids)
            self.assertTrue(row["scope_ids"])
            for key in ("head","tree","base"):
                self.assertTrue(HEX.fullmatch(row[key]))
            if row["tested_commit"] is not None:
                self.assertTrue(HEX.fullmatch(row["tested_commit"]))
            self.assertIs(row["independently_verified"],False)
            self.assertIs(row["functionally_accepted"],False)
            if row["artifact"] is not None:
                self.assertTrue(SHA256.fullmatch(row["artifact"]["sha256"]))
                self.assertTrue(row["hosted_runs"])
            self.assertTrue(all(type(n) is int and n>0 for n in row["tests"].values()))
            self.assertTrue(row["limitations"])
        for row in canonical["batches"]:
            self.assertFalse(row["flags"]["independently_verified"])
            self.assertFalse(row["flags"]["functionally_accepted"])

    def test_stack_preflight_keeps_compatibility_experiment_distinct(self):
        d=json.loads((ROOT/"qualification/stack-integration-preflight.json").read_bytes())
        self.assertEqual(d["bridge"]["pr_order"],[19,20,21,22,23,24])
        self.assertEqual(d["comm"]["pr_order"],[62,63,64,65])
        self.assertTrue(HEX.fullmatch(d["bridge"]["result_tree"]))
        self.assertTrue(HEX.fullmatch(d["comm"]["result_tree"]))
        x=d["targeted_audit"]
        self.assertEqual(x["existing_pin_gate_with_integrated_comm"],"rejected")
        self.assertLess(x["old_comm_original_pin_criteria_passed"],x["criteria_total"])
        self.assertTrue(x["local_integrated_experiment_required_pin_override"])
        for k in ("independently_verified","functionally_accepted","production_ready"):
            self.assertIs(d[k],False)

if __name__=="__main__":unittest.main()
