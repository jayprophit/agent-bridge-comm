import json, unittest
from comm_crypto import (CRYPTO_AVAILABLE, CryptoError, CryptoProvider)
from comm_service import CommService, ServiceError
import os

class CryptoUnavailableTests(unittest.TestCase):
    def test_require_encryption_fails_closed_without_provider(self):
        with self.assertRaises(ServiceError):
            CommService(":memory:", require_encryption=True)
    @unittest.skipIf(CRYPTO_AVAILABLE, "provider installed; unavailable-path test not applicable")
    def test_provider_unavailable_fails_closed(self):
        from comm_crypto import CryptoUnavailable
        with self.assertRaises(CryptoUnavailable):
            CryptoProvider({"k": os.urandom(32)})

@unittest.skipUnless(CRYPTO_AVAILABLE, "cryptography package not installed in this environment")
class CryptoProviderTests(unittest.TestCase):
    def setUp(self):
        self.p = CryptoProvider({"k1": os.urandom(32)})
    def test_roundtrip_both_algorithms_and_aad_binding(self):
        for alg in ("AES-256-GCM", "ChaCha20-Poly1305"):
            env = self.p.encrypt(b"secret payload", aad=b"ctx", algorithm=alg)
            self.assertEqual(self.p.decrypt(env, aad=b"ctx"), b"secret payload")
            with self.assertRaises(CryptoError):
                self.p.decrypt(env, aad=b"wrong")
            bad = dict(env); bad["ciphertext"] = bad["ciphertext"][:-2] + ("A" if bad["ciphertext"][-2] != "A" else "B") + bad["ciphertext"][-1]
            with self.assertRaises(CryptoError):
                self.p.decrypt(bad, aad=b"ctx")
    def test_key_rotation_and_revocation(self):
        env = self.p.encrypt(b"a")
        newkey = os.urandom(32); self.p.rotate_key("k2", newkey)
        env2 = self.p.encrypt(b"b")
        self.assertEqual(env2["key_id"], "k2")
        self.p.revoke_key("k1")
        with self.assertRaises(CryptoError): self.p.decrypt(env)
        self.assertEqual(self.p.decrypt(env2), b"b")
        with self.assertRaises(CryptoError): self.p.encrypt(b"x", key_id="k1")
    def test_service_encrypted_storage_and_tamper(self):
        p = CryptoProvider({"k1": os.urandom(32)})
        svc = CommService(":memory:", secret="hmac", crypto=p)
        r = svc.send("pi", "kai", "REPORT", {"message": "top secret"})
        raw = svc._conn.execute("SELECT payload, payload_enc FROM messages WHERE message_id=?", (r["message_id"],)).fetchone()
        self.assertEqual(raw["payload"], "null")
        self.assertNotIn("top secret", raw["payload_enc"])
        self.assertEqual(svc.inbox("kai")[0]["payload"], {"message": "top secret"})
        self.assertEqual(svc.health()["encryption"], "vetted_crypto_available")
        svc._conn.execute("UPDATE messages SET payload_enc=? WHERE message_id=?",
                          (raw["payload_enc"].replace('"ciphertext":"', '"ciphertext":"A'), r["message_id"]))
        with self.assertRaises(ServiceError):
            svc.inbox("kai")
        svc.close()

if __name__ == "__main__":
    unittest.main()
