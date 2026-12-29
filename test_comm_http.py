import json, os, tempfile, unittest
import socket, ssl, subprocess, threading, time
from comm_service import CommService
from comm_http import handle_api, make_server

class HttpTests(unittest.TestCase):
    def setUp(self):
        self.svc = CommService(":memory:", secret="sec")
        self.tok = "test-token"
        self.web = os.path.join(os.path.dirname(__file__), "web")
    def tearDown(self): self.svc.close()

    def call(self, method, path, body=None, token="test-token", query=None):
        raw = b"" if body is None else json.dumps(body).encode()
        return handle_api(self.svc, method, path, query or {}, raw, token, self.tok, self.web)

    def test_health_no_auth(self):
        st, _, b = handle_api(self.svc, "GET", "/api/health", {}, b"", None, self.tok, self.web)
        self.assertEqual(st, 200); self.assertTrue(json.loads(b)["ok"])

    def test_api_requires_token(self):
        st, _, _ = self.call("GET", "/api/inbox", token=None, query={"recipient": ["kai"]})
        self.assertEqual(st, 401)
        st2, _, _ = handle_api(self.svc, "GET", "/api/inbox", {"recipient": ["kai"]}, b"", None, None, self.web)
        self.assertEqual(st2, 503)

    def test_send_list_ack_flow(self):
        st, _, b = self.call("POST", "/api/messages", {"sender": "pi", "recipient": "kai",
                                                       "act": "REPORT", "payload": {"hello": "world"}})
        self.assertEqual(st, 201); mid = json.loads(b)["message_id"]
        st, _, b = self.call("GET", "/api/inbox", query={"recipient": ["kai"]})
        self.assertEqual(st, 200); self.assertEqual(len(json.loads(b)["messages"]), 1)
        st, _, _ = self.call("POST", f"/api/message/{mid}/ack", {"recipient": "kai"})
        self.assertEqual(st, 200)
        st, _, _ = self.call("GET", f"/api/message/{mid}")
        self.assertEqual(st, 200)

    def test_duplicate_and_conflict_status_codes(self):
        body = {"sender": "pi", "recipient": "kai", "act": "INFORM", "payload": {"x": 1}, "message_id": "m1"}
        self.assertEqual(self.call("POST", "/api/messages", body)[0], 201)
        self.assertEqual(self.call("POST", "/api/messages", body)[0], 200)
        st, _, _ = self.call("POST", "/api/messages", dict(body, payload={"x": 2}))
        self.assertEqual(st, 409)

    def test_bad_json_and_invalid_act(self):
        st, _, _ = handle_api(self.svc, "POST", "/api/messages", {}, b"{bad", "test-token", self.tok, self.web)
        self.assertEqual(st, 400)
        st2, _, _ = self.call("POST", "/api/messages", {"sender": "a", "recipient": "b", "act": "NOPE", "payload": {}})
        self.assertEqual(st2, 400)

    def test_ack_unknown_and_wrong_recipient(self):
        r = self.call("POST", "/api/messages", {"sender": "pi", "recipient": "kai", "act": "INFORM", "payload": {}})
        mid = json.loads(r[2])["message_id"]
        self.assertEqual(self.call("POST", f"/api/message/{mid}/ack", {"recipient": "other"})[0], 403)
        self.assertEqual(self.call("POST", "/api/message/nope/ack", {"recipient": "kai"})[0], 404)

    def test_static_frontend_served_and_traversal_blocked(self):
        for p, needle in (("/", b"Agent-Bridge-Comm"), ("/app.js", b"loadHealth"), ("/styles.css", b"body")):
            st, h, b = handle_api(self.svc, "GET", p, {}, b"", None, self.tok, self.web)
            self.assertEqual(st, 200, p); self.assertIn(needle, b)
        st, _, _ = handle_api(self.svc, "GET", "/../etc/passwd", {}, b"", None, self.tok, self.web)
        self.assertEqual(st, 404)

    def test_deliver_retry_dead_endpoints(self):
        self.assertEqual(self.call("POST", "/api/deliver", {})[0], 200)
        self.assertEqual(self.call("GET", "/api/dead")[0], 200)
        self.assertEqual(self.call("POST", "/api/message/nope/retry", {})[0], 404)


class RealIngressTests(unittest.TestCase):
    """Actual loopback sockets; never contact an external service."""
    def setUp(self):
        self.svc = CommService(":memory:", secret="fixture")
        self.addCleanup(self.svc.close)

    def start(self, *, slots=2, deadline=1.5, tls_context=None):
        self.srv = make_server("127.0.0.1", 0, self.svc, "fixture-token", None,
                               max_connections=slots, request_deadline=deadline,
                               tls_context=tls_context)
        self.thread = threading.Thread(target=self.srv.serve_forever,
                                       kwargs={"poll_interval": .02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(2)
        self.wait_count(0)

    def wait_count(self, expected, timeout=3.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.srv.active_connections == expected:
                return
            time.sleep(.01)
        self.assertEqual(self.srv.active_connections, expected)

    def connect(self):
        return socket.create_connection(self.srv.server_address, timeout=2)

    def roundtrip(self, raw):
        with self.connect() as sock:
            sock.sendall(raw)
            sock.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                try:
                    data = sock.recv(4096)
                except ConnectionResetError:
                    break
                if not data:
                    break
                chunks.append(data)
            result = b"".join(chunks)
        self.wait_count(0)
        return result

    def test_unambiguous_origin_target_query_and_headers(self):
        self.start()
        cases = [
            b"GET http://ignored.invalid/api/health HTTP/1.0\r\n\r\n",
            b"GET //ignored.invalid/api/health HTTP/1.0\r\n\r\n",
            b"GET /api/health#fragment HTTP/1.0\r\n\r\n",
            b"GET /api/inbox?recipient=k&recipient=other HTTP/1.0\r\nAuthorization: Bearer fixture-token\r\n\r\n",
            b"GET /api/inbox?recipient=k&" + b"&".join(b"x%d=1" % i for i in range(9)) + b" HTTP/1.0\r\nAuthorization: Bearer fixture-token\r\n\r\n",
            b"GET /api/inbox?recipient=k HTTP/1.0\r\nAuthorization: Bearer fixture-token\r\nAuthorization: Bearer wrong\r\n\r\n",
            b"GET /api/health HTTP/1.1\r\nHost: a\r\nHost: b\r\n\r\n",
            b"GET /api/health HTTP/1.1\r\n\r\n",
            b"GET /api/inbox?recipient=k HTTP/1.0\r\nAuthorization: Bearer \xff\r\n\r\n",
        ]
        for raw in cases:
            with self.subTest(raw=raw[:80]):
                reply = self.roundtrip(raw)
                self.assertIn(b" 400 ", reply.split(b"\r\n")[0])
                self.assertIn(b'"ok": false', reply)
        long_target = b"GET /" + b"x" * 4096 + b" HTTP/1.0\r\n\r\n"
        self.assertIn(b" 414 ", self.roundtrip(long_target).split(b"\r\n")[0])
        good = b"GET /api/inbox?recipient=k HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer fixture-token\r\n\r\n"
        self.assertIn(b" 200 ", self.roundtrip(good).split(b"\r\n")[0])
        self.assertEqual(self.svc.inbox("k"), [])

    def test_framing_rejected_before_application_mutation(self):
        self.start()
        prefix = b"POST /api/messages HTTP/1.0\r\nAuthorization: Bearer fixture-token\r\n"
        for extra in (b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
                      b"Transfer-Encoding:\r\nContent-Length: 2\r\n\r\n{}",
                      b"Content-Length: +2\r\n\r\n{}",
                      b"Content-Length: 5\r\n\r\n{}"):
            self.assertIn(b" 400 ", self.roundtrip(prefix + extra).split(b"\r\n")[0])
        self.assertIn(b" 413 ", self.roundtrip(prefix + b"Content-Length: 1000001\r\n\r\n").split(b"\r\n")[0])
        self.assertIn(b" 400 ", self.roundtrip(b"GET /api/health HTTP/1.0\r\nContent-Length: 2\r\n\r\n{}").split(b"\r\n")[0])
        self.assertEqual(self.svc.health()["pending"], 0)

    def test_saturation_bounds_workers_and_deadline_recovers_slots(self):
        self.start(slots=1, deadline=1.0)
        with self.connect() as occupied:
            occupied.sendall(b"GET /api/health HTTP/1.0\r\n")
            self.wait_count(1)
            with self.connect() as refused:
                try:
                    refused.sendall(b"GET /api/health HTTP/1.0\r\n\r\n")
                    self.assertEqual(refused.recv(128), b"")
                except (ConnectionResetError, BrokenPipeError):
                    pass
            self.assertLessEqual(self.srv.active_connections, 1)
            self.wait_count(0, timeout=2.5)
        self.assertIn(b" 200 ", self.roundtrip(b"GET /api/health HTTP/1.0\r\n\r\n").split(b"\r\n")[0])

    def test_slow_trickle_cannot_extend_absolute_connection_deadline(self):
        self.start(slots=1, deadline=.5)
        with self.connect() as slow:
            slow.sendall(b"POST /api/messages HTTP/1.0\r\nAuthorization: Bearer fixture-token\r\nContent-Length: 100\r\n\r\n")
            self.wait_count(1)
            # Each write is more frequent than the socket timeout. The total
            # deadline must still end the read before the body is complete.
            until = time.monotonic() + 1.3
            while time.monotonic() < until and self.srv.active_connections:
                try:
                    slow.sendall(b"x")
                except OSError:
                    break
                time.sleep(.06)
            self.wait_count(0, timeout=.3)
        self.assertEqual(self.svc.health()["pending"], 0)

    def test_tls_idle_peer_does_not_block_another_verified_client(self):
        with tempfile.TemporaryDirectory() as td:
            cert, key = os.path.join(td,"cert.pem"), os.path.join(td,"key.pem")
            # Same openssl fixture dependency used by live qualification.
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes",
                            "-keyout",key,"-out",cert,"-days","1","-subj","/CN=localhost",
                            "-addext","subjectAltName=DNS:localhost"],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            server_ctx.load_cert_chain(cert,key)
            client_ctx = ssl.create_default_context(cafile=cert)
            self.start(slots=2, deadline=5.0, tls_context=server_ctx)
            with self.connect() as idle:
                self.wait_count(1)
                with socket.create_connection(self.srv.server_address,timeout=2) as raw:
                    with client_ctx.wrap_socket(raw,server_hostname="localhost") as secure:
                        secure.sendall(b"GET /api/health HTTP/1.0\r\n\r\n")
                        reply = secure.recv(4096)
                        self.assertIn(b" 200 ",reply.split(b"\r\n")[0])
                # The other peer has never sent a client hello.
                self.wait_count(1)
            self.wait_count(0)

    def test_invalid_connection_budgets_refused(self):
        for options in ({"max_connections":True},{"max_connections":0},
                        {"max_connections":257},{"request_deadline":0},
                        {"request_deadline":float("inf")},{"request_deadline":float("nan")}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                make_server("127.0.0.1",0,self.svc,"fixture-token",None,**options)


if __name__ == "__main__":
    unittest.main()
