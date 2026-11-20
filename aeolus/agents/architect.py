from __future__ import annotations

import json

from ..guards import validate_patch
from ..models import AgentError
from .base import Agent, park


class Architect(Agent):
    role = "architect"

    def run(self, packet, error_feedback: str | None = None) -> None:
        t, rt = packet.ticket, self.rt
        arch = rt.repo.read("ARCHITECTURE.md") or ""
        contracts = sorted(rt.repo.snapshot(prefixes=("contracts/",)))
        feedback = f" PREVIOUS ATTEMPT FAILED: {error_feedback}. Please correct." if error_feedback else ""
        for _ in range(2):
            resp = self.ask("Define interface changes, module boundaries, process placement and a task breakdown." + feedback,
                            {"title": t.title, "description": t.description, "modules": t.modules,
                             "requirements": packet.requirements, "architecture_md": arch[:6000],
                             "contract_files": contracts}, packet)
            if resp.get("breaks_decided"):
                raise park(rt, t.id, "decided_change", f"{t.id} would change a Decided item",
                           f"Architect: {resp.get('decided_item', '?')}. {resp.get('notes', '')}",
                           "Approve only if the founder agrees to amend the decision log", "ticket stays parked")
            if resp.get("breaking_schema") and not resp.get("api_version_bump"):
                feedback = " A breaking schema change requires a new API version (api_version_bump=true) and one release of backward support."
                continue
            tasks = resp.get("tasks") or []
            bad = [v for task in tasks for p in task.get("paths", []) for v in validate_patch({p: ""})]
            if not tasks or bad:
                feedback = f" Tasks must be non-empty and use writable paths. Problems: {bad}"
                continue
            packet.interface, packet.tasks = resp.get("interface", {}), tasks
            rt.ledger.append("architecture", self.role, t.id, tasks=[x.get("id") for x in tasks],
                             api_bump=bool(resp.get("api_version_bump")))
            self._persist(packet)
            return
        raise AgentError("architect: could not produce a valid plan")

    def _persist(self, packet):
        d = self.rt.cfg.state / "packets"
        d.mkdir(exist_ok=True)
        (d / f"{packet.ticket.id}.json").write_text(json.dumps(
            {"requirements": packet.requirements, "acceptance": packet.acceptance,
             "interface": packet.interface, "tasks": packet.tasks}), encoding="utf-8")
