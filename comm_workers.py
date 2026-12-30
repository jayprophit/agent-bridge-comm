# SPDX-License-Identifier: AGPL-3.0-or-later
"""Background communication workers and lifecycle runner (Priority B).

Stdlib threading only. Each worker loop is bounded, catches exceptions so a
single failure cannot kill the service, and stops promptly on shutdown event.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable

from comm_service import CommService, ServiceError


class WorkerStats:
    def __init__(self):
        self._lock = threading.Lock()
        self.data: dict[str, Any] = {}

    def record(self, name: str, result: Any, error: str | None = None) -> None:
        with self._lock:
            s = self.data.setdefault(name, {"runs": 0, "errors": 0, "last": None})
            s["runs"] += 1
            if error:
                s["errors"] += 1
                s["last"] = "ERROR:" + error[:120]
            else:
                s["last"] = result
            s["updated_at"] = time.time()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {k: dict(v) for k, v in self.data.items()}


def _loop(name: str, interval: float, stop: threading.Event, stats: WorkerStats,
          fn: Callable[[], Any]) -> None:
    # run once immediately at startup, then every interval
    while not stop.is_set():
        try:
            res = fn()
            stats.record(name, res)
        except Exception as e:  # never let a worker die silently or crash service
            stats.record(name, None, str(e))
        if stop.wait(interval):
            return


class WorkerRunner:
    """Starts delivery, lease recovery, execution reconciliation and retention loops."""

    def __init__(self, service: CommService, *, interval: float = 2.0,
                 backup_dir: str | None = None, backup_interval: float = 300.0,
                 adapter: Callable[[dict], Any] | None = None):
        if not isinstance(interval, (int, float)) or isinstance(interval, bool) or interval <= 0:
            raise ServiceError("invalid worker interval")
        self.service = service
        self.interval = float(interval)
        self.backup_dir = backup_dir
        self.backup_interval = float(backup_interval)
        self.adapter = adapter
        self.stop_event = threading.Event()
        self.stats = WorkerStats()
        self._threads: list[threading.Thread] = []
        self._started = False

    def startup_recovery(self) -> dict[str, Any]:
        """Runs before accepting traffic: recover leases and reconcile uncertain work."""
        out = {}
        try:
            out["deliveries"] = self.service.recover_abandoned_deliveries()
        except Exception as e:
            out["deliveries"] = {"error": str(e)[:120]}
        try:
            out["executions"] = len(self.service.reconcile_executions())
        except Exception as e:
            out["executions"] = {"error": str(e)[:120]}
        self.stats.record("startup_recovery", out)
        return out

    def _backup(self) -> Any:
        if not self.backup_dir:
            return "disabled"
        os.makedirs(self.backup_dir, exist_ok=True)
        dest = os.path.join(self.backup_dir, "comm-backup-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + ".sqlite3")
        res = self.service.backup(dest)
        # retention: keep newest 5 backups
        files = sorted((f for f in os.listdir(self.backup_dir) if f.startswith("comm-backup-") and f.endswith(".sqlite3")),
                       reverse=True)
        removed = 0
        for old in files[5:]:
            try:
                os.remove(os.path.join(self.backup_dir, old)); removed += 1
            except OSError:
                pass
        res["removed_old"] = removed
        return res

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        specs = [
            ("delivery", self.interval, lambda: self.service.deliver_pending(self.adapter)),
            ("lease_recovery", self.interval, lambda: self.service.recover_abandoned_deliveries()),
            ("execution_reconcile", self.interval, lambda: len(self.service.reconcile_executions())),
            ("retention", max(self.interval, 30.0), lambda: self.service.purge_expired()),
        ]
        if self.backup_dir:
            specs.append(("backup", self.backup_interval, self._backup))
        for name, iv, fn in specs:
            t = threading.Thread(target=_loop, args=(name, iv, self.stop_event, self.stats, fn),
                                 name="comm-" + name, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: float = 5.0) -> None:
        self.stop_event.set()
        for t in self._threads:
            t.join(timeout=timeout)
        self._threads.clear()
        self._started = False

    def health(self) -> dict[str, Any]:
        return {"running": self._started, "interval_s": self.interval,
                "backup_enabled": bool(self.backup_dir),
                "threads_alive": sum(1 for t in self._threads if t.is_alive()),
                "stats": self.stats.snapshot()}
