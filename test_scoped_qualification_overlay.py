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

if __name__=="__main__":unittest.main()
