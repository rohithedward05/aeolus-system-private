"""Retrospective agent: lessons ledger, rule proposals, replay-gated promotion, test growth, calibration."""
from __future__ import annotations

import shutil

from ..improve import BenchResult, promotion_gate
from ..models import MERGED
from ..playbook import TUNABLE_ROLES, PlaybookError
from .base import Agent


class Retro(Agent):
    role = "retro"

    def after_ticket(self, packet, res) -> None:
        t, rt = packet.ticket, self.rt
        fails = rt.ledger.query("failure", t.id)
        for f in fails:
            d = f["data"]
            rt.lessons.add(ticket=t.id, tag=d.get("tag"), cls=d.get("cls"), cause=d.get("root_cause"),
                           module=t.area, agent="spec_analyst" if d.get("route") == "spec" else "builder")
        rt.calib.record(t.id, t.estimate_h, res.wall_s, res.attempts, res.tokens)
        if res.status == MERGED or fails:
            self._bank_case(packet)
        if fails:
            self._propose(packet)
        rt.ledger.append("retro", self.role, t.id, failures=len(fails), calibration=rt.calib.factor())

    def _bank_case(self, packet) -> None:
        t, rt = packet.ticket, self.rt
        if "base" not in packet.artefacts:
            return
        from ..sandbox import is_secret_path
        clean_base = {k: v for k, v in packet.artefacts["base"].items() if not is_secret_path(k)}
        rt.bench.add(t.id, {"ticket": t.to_dict(), "requirements": packet.requirements, "acceptance": packet.acceptance,
                            "interface": packet.interface, "tasks": packet.tasks,
                            "oracle": {n: rt.oracle.read(n) for n in rt.oracle.names()
                                       if not n.startswith("test_") or rt.oracle.owner(n) == t.id},
                            "base_files": clean_base})

    def _propose(self, packet) -> None:
        t, rt = packet.ticket, self.rt
        counts = rt.lessons.counts()
        have = {r["tag"] for role in TUNABLE_ROLES for r in rt.playbooks.rules(role)}
        rejected = {r["data"].get("tag"): r["data"].get("count", 0) for r in rt.ledger.query("playbook_rejected")}
        todo = [tag for tag, n in counts.items()
                if n >= rt.cfg.rule_min_occurrences and tag not in have and n > rejected.get(tag, 0)]
        if not todo:
            return
        lessons = [l for l in rt.lessons.all() if l.get("tag") in todo]
        resp = self.ask("Turn these recurring failure causes into concise rules for the right tunable role.",
                        {"lessons": lessons, "tunable_roles": sorted(TUNABLE_ROLES)}, packet)
        for rule in resp.get("rules", []):
            role, tag, text = rule.get("role"), str(rule.get("tag", "")).upper(), rule.get("text", "")
            if role not in TUNABLE_ROLES or not tag or not text:
                rt.ledger.append("playbook_rejected", self.role, t.id, tag=tag, reason="role not tunable or malformed",
                                 count=counts.get(tag, 0))
                continue
            base, cand = self._replay(role, tag, text, t.id)
            ok, why = promotion_gate(base, cand)
            if ok:
                try:
                    v = rt.playbooks.add_rule(role, tag, text, {"ticket": t.id, "why": why})
                    rt.ledger.append("playbook_promoted", self.role, t.id, role=role, tag=tag, version=v, why=why,
                                     base=[base.pass_rate, base.mean_attempts], cand=[cand.pass_rate, cand.mean_attempts])
                except PlaybookError as e:
                    rt.ledger.append("playbook_rejected", self.role, t.id, tag=tag, reason=str(e), count=counts.get(tag, 0))
            else:
                rt.ledger.append("playbook_rejected", self.role, t.id, tag=tag, reason=why, count=counts.get(tag, 0))

    def _replay(self, role, tag, text, case_id) -> tuple[BenchResult, BenchResult]:
        from ..pipeline import Pipeline
        rt = self.rt
        cases = rt.bench.cases(limit=rt.cfg.bench_replay_max, prefer=case_id)

        def run(pbs):
            out = []
            for c in cases:
                eph = rt.ephemeral(pbs)
                try:
                    out.append(Pipeline(eph).run_case(c))
                finally:
                    shutil.rmtree(eph.cfg.project.parent, ignore_errors=True)
            return BenchResult(out)
        return run(rt.playbooks), run(rt.playbooks.overlay(role, tag, text))
