import unittest
from comm_adapters import AdapterError
from comm_ws import (WebSocketAdapter, decode_frame, encode_frame, OP_TEXT)

class WebSocketTests(unittest.TestCase):
    def test_client_frame_encode_mask_and_decode(self):
        raw = encode_frame(b"hello", mask=b"\x01\x02\x03\x04")
        self.assertTrue(raw[1] & 0x80)  # masked
        # decode expects server frames; clear mask bit to decode as server payload
        unmasked = bytes([raw[0], raw[1] & 0x7F]) + b"hello"
        self.assertEqual(decode_frame(unmasked), (OP_TEXT, b"hello", 7))

    def test_server_text_frame_decode_and_incomplete(self):
        frame = bytes([0x81, 0x05]) + b"hello"
        self.assertEqual(decode_frame(frame), (OP_TEXT, b"hello", 7))
        self.assertIsNone(decode_frame(frame[:4]))

    def test_rejects_reserved_and_oversize(self):
        with self.assertRaises(AdapterError): decode_frame(b"\xC1\x00")
        with self.assertRaises(AdapterError): encode_frame(b"x" * 70000)
        with self.assertRaises(AdapterError): decode_frame(bytes([0x81, 127]) + (70000).to_bytes(8, "big"))

    def test_url_validation(self):
        with self.assertRaises(AdapterError): WebSocketAdapter("http://x")
        a = WebSocketAdapter("wss://example.org/ws")
        self.assertEqual(a.kind, "websocket")
        self.assertTrue(a.health()["ok"])

if __name__ == "__main__":
    unittest.main()
