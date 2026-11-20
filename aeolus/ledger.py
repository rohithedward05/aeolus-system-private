"""Append-only, hash-chained ledger. The evidence chain is a by-product."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path


class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seq = 0
        self._head = "0" * 64
        self._seen_events: set[tuple[str, str | None, str]] = set()
        self._listeners: list = []
        if self.path.exists():
            for rec in self.records():
                self._seq, self._head = rec["seq"], rec["hash"]
                d_hash = hashlib.sha256(json.dumps(rec.get("data", {}), sort_keys=True, default=str).encode()).hexdigest()
                self._seen_events.add((rec["kind"], rec.get("ticket"), d_hash))

    @staticmethod
    def _digest(rec: dict) -> str:
        body = {k: v for k, v in rec.items() if k != "hash"}
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    @property
    def head(self) -> str:
        return self._head

    def append(self, kind: str, actor: str, ticket: str | None = None, **data) -> dict:
        with self._lock:
            # Idempotence: skip duplicate ticket state events during resume/replay
            d_hash = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
            event_key = (kind, ticket, d_hash)
            if kind in ("ticket_opened", "ticket_closed") and event_key in self._seen_events:
                return {"seq": self._seq, "kind": kind, "ticket": ticket, "data": data, "hash": self._head}
            self._seen_events.add(event_key)

            self._seq += 1
            rec = {"seq": self._seq, "ts": round(time.time(), 3), "kind": kind,
                   "actor": actor, "ticket": ticket, "data": data, "prev": self._head}
            rec = json.loads(json.dumps(rec, default=str))
            rec["hash"] = self._digest(rec)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
            self._head = rec["hash"]
            for fn in getattr(self, "_listeners", []):
                try:
                    fn(rec)
                except Exception:
                    pass
            return rec

    def records(self):
        if not self.path.exists():
            return
        with self.path.open("r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)

    def query(self, kind=None, ticket=None, actor=None) -> list[dict]:
        return [r for r in self.records()
                if (kind is None or r["kind"] == kind)
                and (ticket is None or r["ticket"] == ticket)
                and (actor is None or r["actor"] == actor)]

    def merged_tickets(self) -> set[str]:
        return {r["ticket"] for r in self.records() if r["kind"] == "code_merged"}

    def verify(self) -> tuple[bool, int | None]:
        prev = "0" * 64
        for rec in self.records():
            if rec["prev"] != prev or rec["hash"] != self._digest(rec):
                return False, rec["seq"]
            prev = rec["hash"]
        return True, None

    def evidence_chain(self, requirement_id: str) -> dict:
        """requirement -> ticket -> test -> code -> review -> run log -> release."""
        reqs = [r for r in self.query("requirement")
                if r["data"].get("id") == requirement_id]
        if not reqs:
            return {"requirement": requirement_id, "found": False}
        req = reqs[-1]
        t = req["ticket"]
        recs = [r for r in self.records() if r["ticket"] == t]
        pick = lambda k: [r["seq"] for r in recs if r["kind"] == k]
        merged = [r for r in recs if r["kind"] == "code_merged"]
        releases = [r["seq"] for r in self.query("release_candidate")
                    if t in r["data"].get("tickets", [])]
        return {
            "requirement": requirement_id, "found": True,
            "clause": req["data"].get("clause"), "ticket": t,
            "tests": req["data"].get("tests", []),
            "test_runs": pick("test_run"),
            "code": [f for m in merged for f in m["data"].get("files", [])],
            "reviews": pick("review"), "guardian": pick("guardian"),
            "run_log": [r["seq"] for r in recs],
            "merged_at_seq": [m["seq"] for m in merged],
            "release_candidates": releases,
            "complete": bool(merged and pick("test_run") and pick("review") and releases),
        }
