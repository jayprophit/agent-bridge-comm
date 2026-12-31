"""Synthetic stale-delivery callback races; no external side effects."""
import json
from pathlib import Path
import tempfile
import threading
import unittest

from comm_service import CommService, ServiceError


class TestDeliveryFencing(unittest.TestCase):
    def setUp(self):
        self.now = [1000.0]
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "queue.db")
        self.a = CommService(self.path,secret="test-signing",clock=lambda:self.now[0],lease_seconds=10,max_attempts=3)
        self.b = CommService(self.path,secret="test-signing",clock=lambda:self.now[0],lease_seconds=10,max_attempts=3)
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)

    def enqueue(self,mid="fence-msg"):
        return self.a.send("pi","kai","REPORT",{"value":mid},message_id=mid,signature_version=2)

    def test_reclaimed_same_worker_fences_stale_success_and_failure(self):
        for old_success in (True,False):
            with self.subTest(old_success=old_success):
                mid="fence-"+str(old_success)
                self.enqueue(mid)
                started_a=threading.Event();started_b=threading.Event()
                release_a=threading.Event();release_b=threading.Event()
                outcomes={};errors=[]
                def callback_a(_):
                    started_a.set()
                    if not release_a.wait(5):raise RuntimeError("test release A timed out")
                    return old_success
                def callback_b(_):
                    started_b.set()
                    if not release_b.wait(5):raise RuntimeError("test release B timed out")
                    return True
                def run(label,service,callback):
                    try:outcomes[label]=service.deliver_pending(callback,worker_id="reused-worker")
                    except BaseException as exc:errors.append(exc)
                ta=threading.Thread(target=run,args=("a",self.a,callback_a))
                tb=threading.Thread(target=run,args=("b",self.b,callback_b))
                ta.start()
                try:
                    self.assertTrue(started_a.wait(3))
                    first=self.a.get(mid)
                    self.now[0]+=11
                    self.assertEqual(self.b.recover_abandoned_deliveries()["recovered"],1)
                    tb.start();self.assertTrue(started_b.wait(3))
                    second=self.b.get(mid)
                    release_a.set();ta.join(3)
                    self.assertFalse(ta.is_alive())
                    self.assertEqual(outcomes["a"],{"delivered":0,"failed":0})
                    self.assertEqual(self.b.get(mid)["status"],"delivering")
                    self.assertNotEqual(first.get("lease_id"),second.get("lease_id"))
                    self.assertEqual(self.b.get(mid)["lease_id"],second["lease_id"])
                    self.assertEqual(self.b.get(mid)["attempts"],1)
                finally:
                    release_a.set();release_b.set();ta.join(5)
                    if tb.ident is not None:tb.join(5)
                self.assertEqual(errors,[])
                self.assertEqual(outcomes["b"],{"delivered":1,"failed":0})
                self.assertEqual(self.b.get(mid)["status"],"delivered")
                self.assertEqual(self.b.get(mid)["attempts"],2)
                self.assertIsNone(self.b.get(mid)["lease_id"])

    def test_expired_lease_cannot_commit_late_callback(self):
        mid=self.enqueue()["message_id"]
        def late(_):
            self.now[0]+=11
            return True
        self.assertEqual(self.a.deliver_pending(late),{"delivered":0,"failed":0})
        self.assertEqual(self.a.get(mid)["status"],"delivering")
        self.assertEqual(self.b.recover_abandoned_deliveries()["recovered"],1)
        self.assertEqual(self.b.get(mid)["status"],"queued")
        self.assertEqual(self.b.deliver_pending(),{"delivered":1,"failed":0})

    def test_ack_while_delivery_active_clears_lease_and_fences_stale_failure(self):
        mid=self.enqueue()["message_id"]
        def ack_then_fail(_):
            signature=self.b.get(mid)["signature"]
            self.assertTrue(self.b.ack(mid,"kai",expected_signature=signature)["ok"])
            return False
        self.assertEqual(self.a.deliver_pending(ack_then_fail),{"delivered":0,"failed":0})
        row=self.a.get(mid)
        self.assertEqual(row["status"],"acked")
        self.assertIsNone(row.get("lease_owner"))
        self.assertIsNone(row.get("lease_id"))
        self.assertIsNone(row.get("lease_until"))

    def test_corrupt_delivery_row_does_not_abort_later_rows(self):
        self.enqueue("bad")
        self.enqueue("good")
        self.a._conn.execute("UPDATE messages SET payload='broken-json' WHERE message_id='bad'")
        seen=[]
        self.assertEqual(self.a.deliver_pending(lambda r:seen.append(r["message_id"])),
                         {"delivered":1,"failed":1})
        self.assertEqual(seen,["good"])
        self.assertEqual(self.a.get("good")["status"],"delivered")
        bad=self.a._conn.execute("SELECT attempts,status FROM messages WHERE message_id='bad'").fetchone()
        self.assertEqual((bad["attempts"],bad["status"]),(1,"queued"))

    def test_callback_cannot_change_attempt_accounting(self):
        mid=self.enqueue()["message_id"]
        def mutate(msg):
            msg["attempts"]=999
            msg["message_id"]="different"
            return True
        self.assertEqual(self.a.deliver_pending(mutate),{"delivered":1,"failed":0})
        self.assertEqual(self.a.get(mid)["attempts"],1)

    def test_expired_message_recovery_does_not_requeue_it(self):
        mid=self.a.send("pi","kai","REPORT",{},message_id="expiring",expires_at=1005.0)["message_id"]
        def expire(_):
            self.now[0]=1011.0
            return True
        self.assertEqual(self.a.deliver_pending(expire),{"delivered":0,"failed":0})
        self.assertEqual(self.b.recover_abandoned_deliveries()["recovered"],1)
        self.assertEqual(self.b.get(mid)["status"],"dead")
        self.assertFalse(self.b.retry_dead(mid)["ok"])

    def test_nonfinite_lease_and_recovery_time_rejected(self):
        for value in (float("nan"),float("inf"),-1,True,10**1000):
            with self.assertRaises(ServiceError):CommService(":memory:",lease_seconds=value)
        for value in (float("nan"),float("inf"),True,10**1000):
            with self.assertRaises(ServiceError):self.a.recover_abandoned_deliveries(now=value)


if __name__ == "__main__":
    unittest.main()
