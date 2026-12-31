import json, socket, tempfile, threading, unittest
from comm_adapters import AdapterError
from comm_transports import (GitHubIssueAdapter, LocalUnixSocketAdapter, SseAdapter,
                             build_github_issue_payload, parse_sse_lines)

class TransportTests(unittest.TestCase):
    def test_parse_sse_lines(self):
        lines = ['data: {"message_id":"a"}\n', '\n', 'data: {"message_id":"b"}\n', '\n']
        out = parse_sse_lines(lines)
        self.assertEqual([e["message_id"] for e in out], ["a", "b"])

    def test_sse_adapter_validation_and_inbound(self):
        with self.assertRaises(AdapterError): SseAdapter("ftp://x")
        a = SseAdapter("https://example.org/events")
        r = a.send({"message_id": "m"})
        self.assertFalse(r["ok"]); self.assertEqual(r["error"], "SSE_IS_INBOUND_ONLY")

    def test_unix_socket_adapter_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = d + "/comm.sock"
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); srv.bind(path); srv.listen(1)
            got = []
            def serve():
                c, _ = srv.accept()
                with c: got.append(json.loads(c.recv(4096).decode()))
                srv.close()
            t = threading.Thread(target=serve); t.start()
            res = LocalUnixSocketAdapter(path).send({"message_id": "ipc-1", "payload": {"v": 1}})
            t.join(timeout=5)
            self.assertTrue(res["ok"]); self.assertEqual(got[0]["message_id"], "ipc-1")

    def test_github_payload_and_missing_token(self):
        p = build_github_issue_payload({"message_id": "gh-1", "sender": "a", "recipient": "b", "act": "REPORT", "payload": {"x": 1}})
        self.assertIn("eb-msg:gh-1", p["body"]); self.assertEqual(p["labels"][-1], "eb-transport")
        with self.assertRaises(AdapterError): build_github_issue_payload({"act": "REPORT"})
        a = GitHubIssueAdapter("jayprophit/agent-bridge-comm", token_env="MISSING_ENV_TOKEN_XYZ")
        self.assertEqual(a.send({"message_id": "gh-1", "act": "REPORT"})["error"], "NO_CREDENTIAL_REF")

if __name__ == "__main__":
    unittest.main()
