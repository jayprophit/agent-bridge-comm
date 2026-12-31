import unittest
from comm_a2a_mcp import (A2AAdapter, JsonRpcError, JsonRpcHttpAdapter,
                          McpHttpAdapter, build_jsonrpc, parse_jsonrpc_response)

class FakeRpc(McpHttpAdapter):
    def __init__(self): self.url = "https://example.org/rpc"; self.kind = "mcp"; self.calls = []
    def call(self, method, params, **kw):
        self.calls.append((method, params)); return {"ok": True, "result": {"echo": params}}

class RpcTests(unittest.TestCase):
    def test_build_and_validate_jsonrpc(self):
        r = build_jsonrpc("tools/list", {}, 1)
        self.assertEqual(r["jsonrpc"], "2.0"); self.assertEqual(r["method"], "tools/list")
        with self.assertRaises(JsonRpcError): build_jsonrpc("", {}, 1)
        with self.assertRaises(JsonRpcError): build_jsonrpc("x", [], 1)
        with self.assertRaises(JsonRpcError): build_jsonrpc("x", {}, True)

    def test_parse_response_success_and_error(self):
        self.assertEqual(parse_jsonrpc_response({"jsonrpc": "2.0", "id": 1, "result": {"a": 1}}), {"a": 1})
        with self.assertRaises(JsonRpcError): parse_jsonrpc_response({"jsonrpc": "2.0", "id": 1, "error": {"message": "bad"}})
        with self.assertRaises(JsonRpcError): parse_jsonrpc_response({"id": 1, "result": 1})
        with self.assertRaises(JsonRpcError): parse_jsonrpc_response({"jsonrpc": "2.0", "id": 1})

    def test_mcp_tools_call_builds_request(self):
        f = FakeRpc(); out = f.tools_call("echo", {"x": 1})
        self.assertTrue(out["ok"]); self.assertEqual(f.calls[-1], ("tools/call", {"name": "echo", "arguments": {"x": 1}}))
        with self.assertRaises(JsonRpcError): f.tools_call("", {})

    def test_a2a_send_message_and_url_validation(self):
        a = A2AAdapter("https://example.org/a2a")
        with self.assertRaises(JsonRpcError): a.send_message({"act": "INFORM"})
        with self.assertRaises(JsonRpcError): JsonRpcHttpAdapter("ftp://x")
        self.assertEqual(McpHttpAdapter("https://example.org/mcp").kind, "mcp")

if __name__ == "__main__":
    unittest.main()
