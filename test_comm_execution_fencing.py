"""Synthetic execution-generation fencing and acceptance state boundaries."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from comm_service import CommService, ServiceError


class TestExecutionFencing(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now=[1000.0]
        path=str(Path(self.temp.name)/"exec.db")
        self.a=CommService(path,clock=lambda:self.now[0],lease_seconds=10)
        self.b=CommService(path,clock=lambda:self.now[0],lease_seconds=10)
        self.addCleanup(self.a.close);self.addCleanup(self.b.close)

    def test_conflicting_key_cannot_bind_another_message(self):
        self.assertTrue(self.a.claim_execution("id","first")["claimed"])
        conflict=self.b.claim_execution("id","other")
        self.assertEqual(conflict,{"claimed":False,"status":"conflict"})
        self.assertEqual(self.a.get_execution("id")["message_id"],"first")

    def test_other_instance_requires_exact_lease_token(self):
        claim=self.a.claim_execution("id","msg")
        self.assertFalse(self.b.start_execution("id"))
        self.assertFalse(self.b.finish_execution("id"))
        self.assertTrue(self.b.start_execution("id",claim_id=claim["claim_id"]))
        self.assertTrue(self.b.finish_execution("id",claim_id=claim["claim_id"]))

    def test_expired_execution_cannot_start_or_finish_before_reconcile(self):
        claim=self.a.claim_execution("id","msg")
        self.now[0]=1011.0
        self.assertFalse(self.a.start_execution("id",claim_id=claim["claim_id"]))
        self.assertFalse(self.a.finish_execution("id",claim_id=claim["claim_id"]))
        rec=self.b.reconcile_executions()
        self.assertEqual(len(rec),1)
        self.assertEqual(rec[0]["status"],"uncertain")

    def test_retry_preserves_binding_and_fences_first_generation(self):
        first=self.a.claim_execution("id","msg")
        self.assertTrue(self.a.start_execution("id"))  # same-instance first generation compatibility
        self.now[0]=1011.0
        r=self.b.reconcile_executions()[0]
        self.assertEqual(r["claim_id"],first["claim_id"])
        self.assertTrue(self.b.resolve_uncertain_execution("id","retry",expected_claim_id=r["claim_id"]))
        self.assertEqual(self.b.get_execution("id")["status"],"retry_ready")
        self.assertEqual(self.b.claim_execution("id","other")["status"],"conflict")
        second=self.b.claim_execution("id","msg")
        self.assertTrue(second["claimed"])
        self.assertEqual(second["generation"],first["generation"]+1)
        self.assertNotEqual(second["claim_id"], first["claim_id"])
        self.assertFalse(self.a.finish_execution("id",claim_id=first["claim_id"]))
        self.assertFalse(self.a.finish_execution("id"))
        self.assertFalse(self.b.finish_execution("id"))   # reissued claim requires explicit token
        self.assertTrue(self.b.start_execution("id",claim_id=second["claim_id"]))
        self.assertTrue(self.b.finish_execution("id",claim_id=second["claim_id"]))
        self.assertEqual(self.b.get_execution("id")["status"],"completed")

    def test_operator_resolution_must_match_uncertain_generation(self):
        first=self.a.claim_execution("id","msg")
        self.now[0]=1011.0
        self.a.reconcile_executions()
        self.assertTrue(self.a.resolve_uncertain_execution("id","retry",expected_claim_id=first["claim_id"]))
        second=self.b.claim_execution("id","msg")
        self.now[0]=1022.0
        self.b.reconcile_executions()
        self.assertFalse(self.a.resolve_uncertain_execution("id","completed",expected_claim_id=first["claim_id"]))
        self.assertFalse(self.b.resolve_uncertain_execution("id","completed"))
        self.assertTrue(self.b.resolve_uncertain_execution("id","failed",expected_claim_id=second["claim_id"]))

    def test_acceptance_cannot_pass_uncompleted_or_stale_execution(self):
        first=self.a.claim_execution("id","msg")
        self.assertEqual(self.a.record_acceptance("id","passed","test-evidence","reviewer")["error"],
                         "EXECUTION_NOT_COMPLETED")
        self.assertTrue(self.a.record_acceptance("id","pending","pending-review","reviewer")["ok"])
        self.now[0]=1011.0
        self.a.reconcile_executions()
        self.assertTrue(self.a.resolve_uncertain_execution("id","retry",expected_claim_id=first["claim_id"]))
        second=self.b.claim_execution("id","msg")
        self.assertFalse(self.b.get_acceptance("id")["current_generation_matches"])
        self.assertTrue(self.b.finish_execution("id",claim_id=second["claim_id"]))
        self.assertEqual(self.a.record_acceptance("id","passed","old-review","reviewer",
                           expected_claim_id=first["claim_id"])["error"],"EXECUTION_CLAIM_MISMATCH")
        self.assertTrue(self.b.record_acceptance("id","passed","new-review","reviewer",
                                               expected_claim_id=second["claim_id"])["ok"])
        self.assertTrue(self.b.get_acceptance("id")["current_generation_matches"])

    def test_schema5_legacy_records_preserved_but_not_false_current_claims(self):
        path=str(Path(self.temp.name)/"legacy5.db")
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE schema_version(version INTEGER NOT NULL);
                INSERT INTO schema_version VALUES(5);
                CREATE TABLE executions(execution_key TEXT PRIMARY KEY,message_id TEXT NOT NULL,
                    status TEXT NOT NULL,created_at REAL NOT NULL,updated_at REAL NOT NULL,lease_until REAL);
                CREATE TABLE execution_acceptance(execution_key TEXT PRIMARY KEY,status TEXT NOT NULL,
                    evidence TEXT NOT NULL,reviewer TEXT NOT NULL,updated_at REAL NOT NULL);
                INSERT INTO executions VALUES('legacy-active','m1','running',990,995,1005);
                INSERT INTO executions VALUES('legacy-complete','m2','completed',990,995,NULL);
                INSERT INTO execution_acceptance VALUES('legacy-complete','passed','old evidence','legacy reviewer',995);
            """)
        migrated=CommService(path,clock=lambda:self.now[0],lease_seconds=10)
        self.addCleanup(migrated.close)
        self.assertEqual(migrated.health()["schema_version"],6)
        self.assertEqual(migrated.get_execution("legacy-complete")["status"],"completed")
        a=migrated.get_acceptance("legacy-complete")
        self.assertEqual(a["evidence"],"old evidence")
        self.assertFalse(a["current_generation_matches"])
        self.assertEqual(migrated.record_acceptance("legacy-complete","passed","another","reviewer")["error"],
                         "EXECUTION_CLAIM_UNBOUND")
        self.assertFalse(migrated.finish_execution("legacy-active"))
        self.now[0]=1006.0
        self.assertEqual(migrated.reconcile_executions()[0]["status"],"uncertain")
        self.assertTrue(migrated.resolve_uncertain_execution("legacy-active","retry"))
        c=migrated.claim_execution("legacy-active","m1")
        self.assertEqual(c["generation"],2)
        self.assertFalse(migrated.finish_execution("legacy-active"))
        self.assertTrue(migrated.finish_execution("legacy-active",claim_id=c["claim_id"]))

    def test_invalid_lease_durations_are_never_stored(self):
        for d in (float("nan"),float("inf"),True,0,-1,10**1000):
            with self.assertRaises(ServiceError):
                self.a.claim_execution("id","msg",lease_seconds=d)
        self.assertIsNone(self.a.get_execution("id"))


if __name__=="__main__":
    unittest.main()
