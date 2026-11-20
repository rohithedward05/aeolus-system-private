"""Marshal: orders tickets, runs independent ones in parallel, parks what needs the founder,
syncs founder decisions, and cuts release candidates. Never writes code or judges correctness."""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from .agents.base import park
from .agents.release import Release
from .models import CANCELLED, MERGED, PARKED, PENDING, RUNNING, Stop, Ticket
from .pipeline import Pipeline

KIND_FOR_HUMAN = {"legal", "spend", "human_task"}


class TicketBook:
    def __init__(self, roadmap: dict, state_file: Path):
        self.roadmap, self.path, self._lock = roadmap, Path(state_file), threading.Lock()
        saved = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.tickets: dict[str, Ticket] = {}
        for d in roadmap["tickets"]:
            t = Ticket.from_dict(d)
            s = saved.get(t.id)
            if s:
                t.status = PENDING if s["status"] == RUNNING else s["status"]
                t.attempts, t.founder_ok = s.get("attempts", 0), s.get("founder_ok", [])
            self.tickets[t.id] = t

    def save(self):
        with self._lock:
            self.path.write_text(json.dumps({i: {"status": t.status, "attempts": t.attempts, "founder_ok": t.founder_ok}
                                             for i, t in self.tickets.items()}, indent=1), encoding="utf-8")

    def release(self, rid: str) -> list[Ticket]:
        return [t for t in self.tickets.values() if t.release == rid]


class Marshal:
    def __init__(self, rt, roadmap: dict):
        self.rt, self.roadmap = rt, roadmap
        self.book = TicketBook(roadmap, rt.cfg.state / "tickets.json")
        self.pipeline = Pipeline(rt)
        self.release = Release(rt)

    # -------------------------------------------------------- founder decisions
    def sync_queue(self) -> int:
        n = 0
        for item in self.rt.queue.items:
            if item.status == "open" or item.applied:
                continue
            for tid in item.blocks:
                t = self.book.tickets.get(tid)
                if not t or t.status not in (PARKED,):
                    continue
                if item.status == "approved":
                    if item.kind in t.requires_founder and item.kind not in t.founder_ok:
                        t.founder_ok.append(item.kind)
                    if t.kind == "human":
                        t.status = MERGED                      # the founder did the human task
                    else:
                        t.status, t.attempts = PENDING, 0
                else:
                    t.status = CANCELLED
                self.rt.ledger.append("founder_decision", "marshal", tid, queue_id=item.id, decision=item.status, queue_kind=item.kind)
                n += 1
            item.applied = True
        self.rt.queue._save()
        if n:
            self.book.save()
        return n

    def _gate_founder_items(self, tickets):
        for t in tickets:
            if t.status != PENDING:
                continue
            missing = [k for k in t.requires_founder if k not in t.founder_ok]
            if not missing:
                continue
            kind = missing[0]
            if t.kind == "human":
                self.rt.queue.add(kind, t.id, t.title, "A human task the agents cannot do.",
                                  "Do it when convenient, then approve to mark it done", "dependants carry on without it")
            else:
                self.rt.queue.add(kind, t.id, f"{t.id} needs your approval ({kind})", t.title,
                                  "Approve only after reviewing against the Charter", "ticket stays parked")
            t.status = PARKED
            self.rt.ledger.append("parked", "marshal", t.id, queue_kind=kind, reason="requires founder")
        self.book.save()

    # ----------------------------------------------------------------- scheduling
    def _done(self, tid: str) -> bool:
        t = self.book.tickets.get(tid)
        return bool(t and t.status == MERGED)

    def run(self, releases: list[str] | None = None, parallel: int | None = None) -> dict:
        cfg, rt = self.rt.cfg, self.rt
        parallel = parallel or cfg.max_parallel
        rels = [r for r in self.roadmap["releases"] if not releases or r["id"] in releases]
        tickets = [t for r in rels for t in self.book.release(r["id"])]
        rt.watchdog.start()
        self.sync_queue()
        self._gate_founder_items(tickets)
        deferred, running, merged_now = set(), {}, 0
        with ThreadPoolExecutor(parallel, thread_name_prefix="ticket") as ex:
            while True:
                ready = [t for t in tickets if t.status == PENDING and t.id not in running and t.id not in deferred
                         and all(self._done(d) for d in t.deps)]
                while ready and len(running) < parallel:
                    t = ready.pop(0)
                    t.status = RUNNING
                    self.book.save()
                    running[t.id] = ex.submit(self.pipeline.run_ticket, t)
                if not running:
                    break
                done, _ = wait(running.values(), return_when=FIRST_COMPLETED)
                for tid in [k for k, f in running.items() if f in done]:
                    res = running.pop(tid).result()
                    t = self.book.tickets[tid]
                    if res.status == MERGED:
                        t.status, merged_now = MERGED, merged_now + 1
                    elif res.status == "deferred":
                        t.status = PENDING
                        deferred.add(tid)
                    else:
                        t.status = PARKED
                    self.book.save()
        rt.watchdog.stop()
        cands = {}
        for r in rels:
            ts = self.book.release(r["id"])
            if ts and all(t.status in (MERGED, CANCELLED) for t in ts if t.kind != "human") and any(t.status == MERGED for t in ts):
                cur = rt.cfg.state / "releases" / r["id"] / "candidate.json"
                if cur.exists() and json.loads(cur.read_text(encoding="utf-8")).get("state") == "ready" and merged_now == 0:
                    cands[r["id"]] = "ready"
                    continue
                cands[r["id"]] = self.release.run(r, ts, list(self.book.tickets.values()))["state"]
        left = [t for t in tickets if t.status in (PENDING, PARKED)]
        return {"merged_now": merged_now, "candidates": cands, "deferred": sorted(deferred),
                "parked": [t.id for t in tickets if t.status == PARKED],
                "waiting": [t.id for t in tickets if t.status == PENDING],
                "all_done": not left}

    def status_header(self) -> str:
        c = {}
        for t in self.book.tickets.values():
            c[t.status] = c.get(t.status, 0) + 1
        f = self.rt.calib.factor()
        pb = sum(self.rt.playbooks.version(r) for r in ("builder", "spec_analyst", "architect", "debugger", "reviewer"))
        return (f"AEOLUS digest | tickets: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())) +
                (f" | actual/estimate time x{f:.3f}" if f else "") + f" | playbook updates: {pb}")
