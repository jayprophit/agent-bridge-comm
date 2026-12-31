#!/usr/bin/env python3
"""Live HTTPS qualification of the real comm_http server process.

Starts the actual server with temporary TLS certs, tests verified HTTPS,
hostname/cert rejection, authentication, duplicate/conflict, concurrency,
server termination + restart persistence, and (on CI) the browser dashboard.
"""
import concurrent.futures, json, os, signal, socket, ssl, subprocess, sys, tempfile, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

results = []
def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + (" | " + str(detail)[:180] if detail else ""), flush=True)

def make_certs(dirpath):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    import ipaddress
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime.now(timezone.utc) - timedelta(minutes=5))
            .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_path = os.path.join(dirpath, "server.crt"); key_path = os.path.join(dirpath, "server.key")
    with open(cert_path, "wb") as f: f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(key_path, "wb") as f: f.write(key.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    return cert_path, key_path

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def call(url, method="GET", body=None, token=None, context=None, timeout=10):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    headers = {"Content-Type": "application/json"}
    if token: headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try: payload = json.loads(e.read().decode())
        except Exception: payload = {}
        return e.code, payload

def start_server(port, db, cert, key, token, secret, extra_args=None, extra_env=None):
    env = dict(os.environ, COMM_API_TOKEN=token, COMM_SIGNING_SECRET=secret)
    if extra_env: env.update(extra_env)
    cmd = [sys.executable, "comm_http.py", "--db", db, "--host", "127.0.0.1",
           "--port", str(port), "--web", "web", "--tls-cert", cert, "--tls-key", key,
           "--rate-limit", "500"] + list(extra_args or [])
    return subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

def wait_ready(url, context, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        try:
            st, _ = call(url + "/api/health", context=context, timeout=2)
            if st == 200: return True
        except Exception:
            time.sleep(0.4)
    return False

def main():
    if os.environ.get("QUAL_SKIP_BROWSER") == "1":
        pass
    os.makedirs("evidence", exist_ok=True)
    token = "run-token-" + os.urandom(8).hex()
    secret = "signing-secret-" + os.urandom(8).hex()
    with tempfile.TemporaryDirectory() as td:
        cert, key = make_certs(td)
        db = os.path.join(td, "live.sqlite3")
        port = free_port()
        base = f"https://localhost:{port}"
        ctx = ssl.create_default_context(cafile=cert)
        proc = start_server(port, db, cert, key, token, secret)
        try:
            ready = wait_ready(base, ctx)
            check("server_started_https", ready)
            if not ready:
                raise RuntimeError("server did not become ready")
            st, data = call(base + "/api/health", context=ctx)
            check("https_health_verified_cert", st == 200 and data.get("ok"), data)
            check("execution_schema_v6", st == 200 and data.get("service", {}).get("schema_version") == 6, st)
            # invalid CA rejected
            try:
                call(base + "/api/health", context=ssl.create_default_context())
                check("untrusted_certificate_rejected", False, "accepted untrusted cert")
            except Exception as e:
                check("untrusted_certificate_rejected", "CERTIFICATE_VERIFY_FAILED" in str(e) or "certificate" in str(e).lower(), repr(e)[:160])
            # hostname mismatch rejected (cert only valid for localhost)
            try:
                call(f"https://127.0.0.1:{port}/api/health", context=ctx)
                check("hostname_mismatch_rejected", False, "accepted IP hostname")
            except Exception as e:
                check("hostname_mismatch_rejected", "hostname" in str(e).lower() or "ip address" in str(e).lower(), repr(e)[:160])
            # auth
            st, _ = call(base + "/api/messages", "POST", {"sender": "pi", "recipient": "kai", "act": "REPORT", "payload": {}}, context=ctx)
            check("unauthenticated_write_rejected", st == 401, st)
            msg = {"sender": "pi", "recipient": "kai", "act": "REPORT", "payload": {"cycle": 1}, "message_id": "live-1"}
            st, d1 = call(base + "/api/messages", "POST", msg, token=token, context=ctx)
            check("authenticated_send", st == 201 and d1.get("ok"), d1)
            st, d2 = call(base + "/api/messages", "POST", msg, token=token, context=ctx)
            check("duplicate_idempotent", st == 200 and d2.get("duplicate"), d2)
            st, d3 = call(base + "/api/messages", "POST", dict(msg, payload={"cycle": 2}), token=token, context=ctx)
            check("replay_conflict_rejected", st == 409 and d3.get("error") == "CONFLICT_REPLAY", d3)
            st, inbox = call(base + "/api/inbox?recipient=kai", token=token, context=ctx)
            check("inbox_lists_message", st == 200 and len(inbox.get("messages", [])) == 1, inbox.get("count"))
            st, _ = call(base + "/api/message/live-1/ack", "POST", {"recipient": "kai"}, token=token, context=ctx)
            check("acknowledge", st == 200, st)
            # Strict signed v2 route and metadata exact-replay checks.
            v2 = dict(msg, message_id="live-v2", signature_version=2, expires_at=time.time()+300,
                      correlation_id="cycle-1", dedupe_key="live-v2")
            st, _ = call(base + "/api/messages", "POST", v2, token=token, context=ctx)
            check("v2_expiring_send", st == 201, st)
            st, vr = call(base + "/api/message/live-v2", token=token, context=ctx)
            check("v2_signed_metadata", st == 200 and vr.get("signature_valid") is True
                  and vr.get("message", {}).get("signature_version") == 2
                  and vr.get("message", {}).get("expires_at") == v2["expires_at"], st)
            st_delivery, delta = call(base + "/api/deliver", "POST", {}, token=token, context=ctx)
            st_row, delivered_row = call(base + "/api/message/live-v2", token=token, context=ctx)
            delivered_message = delivered_row.get("message", {})
            check("delivery_lease_fields_cleared", st_delivery == 200 and delta.get("delivered", 0) >= 1
                  and st_row == 200 and delivered_message.get("status") == "delivered"
                  and delivered_message.get("lease_owner") is None
                  and delivered_message.get("lease_until") is None and "lease_id" not in delivered_message
                  and delivered_row.get("signature_valid") is True, st_row)
            st, changed = call(base + "/api/messages", "POST", dict(v2, correlation_id="other"),
                               token=token, context=ctx)
            check("metadata_replay_conflict", st == 409 and changed.get("error") == "CONFLICT_REPLAY", st)
            st, bad = call(base + "/api/messages", "POST",
                           b'{"sender":"pi","sender":"pi","recipient":"kai","act":"REPORT","payload":{}}',
                           token=token, context=ctx)
            check("duplicate_json_rejected", st == 400 and bad.get("error") == "BAD_JSON", st)
            # concurrency
            def send_one(i):
                return call(base + "/api/messages", "POST",
                            {"sender": "pi", "recipient": "kai", "act": "INFORM", "payload": {"n": i}}, token=token, context=ctx)[0]
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                statuses = list(ex.map(send_one, range(16)))
            check("concurrent_http_clients", all(s == 201 for s in statuses), statuses)
            # Real bounded page endpoint, fixed sweep highwater and strict query.
            st, page = call(base + "/api/inbox-page?recipient=kai&limit=2", token=token, context=ctx)
            check("bounded_inbox_page", st == 200 and page.get("page_version") == 1
                  and len(page.get("messages", [])) == 2 and page.get("has_more") is True, st)
            st_new, _ = call(base + "/api/messages", "POST", dict(msg, message_id="late-page"),
                             token=token, context=ctx)
            st, page2 = call(base + "/api/inbox-page?recipient=kai&limit=2&after_sequence="
                             + str(page.get("next_sequence", -1)) + "&through_sequence="
                             + str(page.get("through_sequence", -1)), token=token, context=ctx)
            check("inbox_sweep_highwater", st_new == 201 and st == 200
                  and page2.get("through_sequence") == page.get("through_sequence")
                  and page2.get("after_sequence") == page.get("next_sequence")
                  and all(r.get("sequence", -1) <= page.get("through_sequence", -1)
                          and r.get("message_id") != "late-page" for r in page2.get("messages", [])), st)
            st, _ = call(base + "/api/inbox-page?recipient=kai&limit=1&limit=2", token=token, context=ctx)
            check("inbox_ambiguous_query_rejected", st == 400, st)
            # browser automation
            if os.environ.get("QUAL_SKIP_BROWSER") == "1":
                check("browser_dashboard", False, "skipped by QUAL_SKIP_BROWSER")
            else:
                env = dict(os.environ, QUAL_URL=base, QUAL_TOKEN=token)
                br = subprocess.run([sys.executable, "qualification/browser_check.py"], env=env,
                                    capture_output=True, text=True, timeout=180)
                try: bdata = json.loads(br.stdout.strip().splitlines()[-1] if br.stdout.strip() else "{}")
                except Exception: bdata = {"stdout": br.stdout[-300:], "stderr": br.stderr[-300:]}
                if "{" in br.stdout:
                    try: bdata = json.loads(br.stdout[br.stdout.index("{"):])
                    except Exception: pass
                with open("evidence/browser.json", "w") as f: json.dump(bdata, f, indent=1)
                check("browser_dashboard", br.returncode == 0 and bool(bdata.get("ok")), bdata)
            # process termination + restart persistence
            proc.terminate()
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            proc2 = start_server(port, db, cert, key, token, secret)
            try:
                check("server_restart_ready", wait_ready(base, ctx))
                st, row = call(base + "/api/message/live-1", token=token, context=ctx)
                check("persistence_after_restart", st == 200 and row.get("message", {}).get("message_id") == "live-1", row.get("message", {}).get("status"))
                check("signature_valid_after_restart", row.get("signature_valid") is True, row.get("signature_valid"))
                st, vr = call(base + "/api/message/live-v2", token=token, context=ctx)
                check("v2_signature_survives_restart", st == 200 and vr.get("signature_valid") is True
                      and vr.get("message", {}).get("signature_version") == 2, st)
                st, wrong = call(base + "/api/message/live-v2/ack", "POST", {"recipient":"kai"},
                                 token=token, context=ctx)
                check("v2_ack_requires_signature", st == 409 and wrong.get("error") == "ACK_SIGNATURE_MISMATCH", st)
                st, receipt = call(base + "/api/message/live-v2/ack", "POST",
                                   {"recipient":"kai", "expected_signature":vr.get("message", {}).get("signature")},
                                   token=token, context=ctx)
                check("v2_ack_exact_signature", st == 200 and receipt.get("ok") is True, st)
                st, sync = call(base + "/api/inbox?recipient=kai", token=token, context=ctx)
                check("inbox_survives_restart", st == 200 and len(sync.get("messages", [])) >= 16, len(sync.get("messages", [])))
            finally:
                proc2.terminate()
                try: proc2.wait(timeout=10)
                except subprocess.TimeoutExpired: proc2.kill(); proc2.wait()
            # encrypted-storage live operation (AES-256-GCM via cryptography)
            import base64, sqlite3
            enc_db = os.path.join(td, "enc.sqlite3")
            enc_port = free_port()
            enc_base = f"https://localhost:{enc_port}"
            ckey = base64.b64encode(os.urandom(32)).decode()
            keys_json = json.dumps({"k1": ckey})
            ep = start_server(enc_port, enc_db, cert, key, token, secret,
                              ["--encryption-required", "--crypto-active-key", "k1"],
                              {"COMM_CRYPTO_KEYS": keys_json})
            try:
                ok_ready = wait_ready(enc_base, ctx)
                check("encrypted_server_ready", ok_ready)
                st, h = call(enc_base + "/api/health", context=ctx)
                check("encrypted_health_provider", st == 200 and h.get("service", {}).get("encryption") == "vetted_crypto_available", h.get("service", {}).get("encryption"))
                marker = "never-plaintext-marker-" + os.urandom(4).hex()
                st, sr = call(enc_base + "/api/messages", "POST",
                              {"sender": "pi", "recipient": "kai", "act": "REPORT", "payload": {"secret": marker}},
                              token=token, context=ctx)
                check("encrypted_send", st == 201 and sr.get("ok"), sr)
                st, ib = call(enc_base + "/api/inbox?recipient=kai", token=token, context=ctx)
                got = ib.get("messages", [{}])[0].get("payload", {}).get("secret") if ib.get("messages") else None
                check("encrypted_roundtrip", st == 200 and got == marker, got == marker)
                con = sqlite3.connect(enc_db)
                row = con.execute("SELECT payload, payload_enc FROM messages").fetchone()
                con.close()
                check("plaintext_not_stored", row is not None and row[0] == "null" and row[1] and marker not in row[1], "ciphertext stored" if row else "no row")
                rawdb = open(enc_db, "rb").read()
                check("plaintext_absent_from_db_file", marker.encode() not in rawdb, len(rawdb))
            finally:
                ep.terminate()
                try: ep.wait(timeout=10)
                except subprocess.TimeoutExpired: ep.kill(); ep.wait()
        finally:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=10)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            if os.path.exists(db):
                import shutil; shutil.copy2(db, "evidence/live.sqlite3")
    summary = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "ok": all(r["ok"] for r in results), "total": len(results),
               "passed": sum(1 for r in results if r["ok"]), "results": results}
    with open("evidence/live_qualification.json", "w") as f: json.dump(summary, f, indent=2)
    print(json.dumps(summary, indent=1))
    return 0 if summary["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
