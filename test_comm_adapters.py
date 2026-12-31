import tempfile, unittest
from comm_adapters import (AdapterError, AdapterRegistry, FileDropAdapter,
                           WebhookAdapter)

class FakeAdapter:
    kind = "fake"
    def __init__(self): self.sent = []
    def send(self, message, endpoint=None):
        self.sent.append((message["message_id"], endpoint)); return {"ok": True}
    def health(self): return {"ok": True}

class AdapterTests(unittest.TestCase):
    def test_registry_add_remove_and_deliver(self):
        reg = AdapterRegistry(); f = FakeAdapter()
        reg.register("local", f)
        self.assertEqual(reg.deliver("local", {"message_id": "m1"})["ok"], True)
        self.assertEqual(f.sent, [("m1", None)])
        self.assertTrue(reg.unregister("local"))
        self.assertFalse(reg.unregister("local"))
        with self.assertRaises(AdapterError): reg.deliver("local", {"message_id": "m1"})
        with self.assertRaises(AdapterError): reg.get("missing")

    def test_duplicate_registration_requires_replace(self):
        reg = AdapterRegistry(); reg.register("a", FakeAdapter())
        with self.assertRaises(AdapterError): reg.register("a", FakeAdapter())
        self.assertTrue(reg.register("a", FakeAdapter(), replace=True)["ok"])
        self.assertEqual(len(reg.list()), 1)

    def test_file_drop_atomic_roundtrip_and_pending(self):
        with tempfile.TemporaryDirectory() as d:
            a = FileDropAdapter(d)
            r = a.send({"message_id": "m2", "payload": {"v": 1}})
            self.assertTrue(r["ok"]); self.assertEqual(a.health()["pending_files"], 1)
            self.assertEqual(a.receive()[0]["message_id"], "m2")

    def test_webhook_requires_https_unless_allow_http(self):
        with self.assertRaises(AdapterError): WebhookAdapter("ftp://x")
        with self.assertRaises(AdapterError): WebhookAdapter("http://example.org/hook")
        w = WebhookAdapter("http://example.org/hook", allow_http=True)
        self.assertEqual(w.kind, "webhook")

if __name__ == "__main__":
    unittest.main()
