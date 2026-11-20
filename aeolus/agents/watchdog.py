"""Watchdog: outside the loop. Detects stalls, budget overruns, repeated identical diffs.
Agents get no handle on it; only the pipeline does. It halts at step boundaries
(a blocked LLM call is bounded by its own timeout)."""
from __future__ import annotations

import threading
import time
from collections import Counter


class Watchdog:
    def __init__(self, stall_s: float, ledger, clock=time.monotonic, repeat_limit: int = 3):
        self.stall_s, self.ledger, self.clock, self.repeat_limit = stall_s, ledger, clock, repeat_limit
        self._lock = threading.Lock()
        self._beat: dict[str, float] = {}
        self._budget: dict[str, object] = {}
        self._diffs: dict[str, Counter] = {}
        self._halt: dict[str, str] = {}
        self._thread = None
        self._stop = threading.Event()

    def watch(self, ticket: str, budget) -> None:
        with self._lock:
            self._beat[ticket], self._budget[ticket] = self.clock(), budget
            self._diffs[ticket] = Counter()
            self._halt.pop(ticket, None)

    def unwatch(self, ticket: str) -> None:
        with self._lock:
            for d in (self._beat, self._budget, self._diffs):
                d.pop(ticket, None)

    def beat(self, ticket: str, step: str = "") -> None:
        with self._lock:
            if ticket in self._beat:
                self._beat[ticket] = self.clock()

    def note_patch(self, ticket: str, digest: str) -> bool:
        """True if the same diff has now been produced repeat_limit times."""
        with self._lock:
            c = self._diffs.setdefault(ticket, Counter())
            c[digest] += 1
            hit = c[digest] >= self.repeat_limit
            if hit:
                self._halt[ticket] = reason = f"agent loop: identical diff produced {c[digest]} times"
        if hit:
            self.ledger.append("watchdog_halt", "watchdog", ticket, reason=reason)
        return hit

    def check(self) -> list[tuple[str, str]]:
        halts = []
        with self._lock:
            now = self.clock()
            for t, last in list(self._beat.items()):
                reason = None
                if now - last > self.stall_s:
                    reason = f"stalled: no heartbeat for {now - last:.0f}s"
                else:
                    b = self._budget.get(t)
                    reason = b.exhausted() if b else None
                if reason and t not in self._halt:
                    self._halt[t] = reason
                    halts.append((t, reason))
        for t, r in halts:
            self.ledger.append("watchdog_halt", "watchdog", t, reason=r)
        return halts

    def halted(self, ticket: str) -> str | None:
        self.check()
        return self._halt.get(ticket)

    def clear(self, ticket: str) -> None:
        with self._lock:
            self._halt.pop(ticket, None)
            self._diffs[ticket] = Counter()

    def start(self, interval: float = 5.0) -> None:
        self._stop.clear()
        def loop():
            while not self._stop.wait(interval):
                self.check()
        self._thread = threading.Thread(target=loop, daemon=True, name="aeolus-watchdog")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
