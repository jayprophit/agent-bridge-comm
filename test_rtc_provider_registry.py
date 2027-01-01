import unittest
from rtc_provider_registry import RTCProviderRegistry, RTCError, PROVIDERS

class RTCRegistryTests(unittest.TestCase):
    def setUp(self): self.r=RTCProviderRegistry()
    def test_all_candidates(self):
        self.assertEqual(len(PROVIDERS),10)
        self.assertTrue(all(p["status"]=="candidate" for p in PROVIDERS.values()))
    def test_self_hostable_list(self):
        self.assertEqual(self.r.self_hostable_candidates(),["jitsi","livekit","mediasoup","openvidu"])
    def test_managed_requires_owner_authorisation(self):
        with self.assertRaises(RTCError):
            self.r.transition("daily","configured")
        p=self.r.transition("daily","configured",owner_authorised=True)
        self.assertEqual(p["status"],"configured")
    def test_tested_requires_evidence(self):
        with self.assertRaises(RTCError):
            self.r.transition("jitsi","tested",owner_authorised=True)
        p=self.r.transition("jitsi","tested",evidence_ref="test:1",owner_authorised=True)
        self.assertEqual(p["evidence_ref"],"test:1")
    def test_unknown_provider_and_status_rejected(self):
        with self.assertRaises(RTCError): self.r.get("unknown")
        with self.assertRaises(RTCError): self.r.transition("jitsi","bogus",owner_authorised=True)
    def test_deterministic_serialise(self):
        self.assertEqual(self.r.serialise(), RTCProviderRegistry().serialise())

if __name__=="__main__": unittest.main()
