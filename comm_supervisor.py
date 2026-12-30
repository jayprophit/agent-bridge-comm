#!/usr/bin/env python3
"""Minimal process supervisor for comm_http.py: restart on exit, graceful shutdown."""
import argparse, json, os, signal, subprocess, sys, time

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pidfile", default="")
    ap.add_argument("--restart-delay", type=float, default=1.0)
    ap.add_argument("--max-restarts", type=int, default=20)
    ap.add_argument("child", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    child_args = args.child
    if child_args and child_args[0] == "--":
        child_args = child_args[1:]
    if not child_args:
        print("No child command given.", file=sys.stderr)
        return 2
    stopping = {"v": False}
    child = {"p": None}

    def stop(signum, frame):
        stopping["v"] = True
        p = child["p"]
        if p is not None and p.poll() is None:
            try: p.terminate()
            except Exception: pass

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    here = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(here, "comm_http.py")
    restarts = 0
    while not stopping["v"] and restarts <= args.max_restarts:
        proc = subprocess.Popen([sys.executable, script] + child_args)
        child["p"] = proc
        if args.pidfile:
            try:
                with open(args.pidfile, "w") as f: f.write(str(proc.pid))
            except OSError:
                pass
        print(json.dumps({"event": "child_started", "pid": proc.pid, "restarts": restarts}), flush=True)
        while proc.poll() is None and not stopping["v"]:
            time.sleep(0.1)
        if stopping["v"]:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait()
            print(json.dumps({"event": "supervisor_stopping"}), flush=True)
            break
        restarts += 1
        delay = min(args.restart_delay * (2 ** min(restarts - 1, 4)), 30.0)
        print(json.dumps({"event": "child_exited", "code": proc.returncode, "restart_in_s": delay if restarts <= args.max_restarts else None}), flush=True)
        if restarts <= args.max_restarts:
            end = time.time() + delay
            while time.time() < end and not stopping["v"]:
                time.sleep(0.1)
    if restarts > args.max_restarts:
        print(json.dumps({"event": "max_restarts_exceeded", "restarts": restarts - 1}), flush=True)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
