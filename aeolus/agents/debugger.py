from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .base import Agent

STAGES = ["codes", "doppler", "front_end", "quantisation"]


@dataclass
class Diagnosis:
    root_cause: str
    tag: str
    route: str
    fix_task: str
    spec_question: str = ""
    children: list = field(default_factory=list)


def bisect_stage(failing: list[dict]) -> str | None:
    """First failing stage in signal-chain order (codes -> Doppler -> front end -> quantisation)."""
    ids = " ".join(f["id"] for f in failing)
    for s in STAGES:
        if f"stage_{s}" in ids:
            return s
    return None


class Debugger(Agent):
    role = "debugger"

    def run(self, packet, failure, rung: int) -> Diagnosis:
        payload = {"failure": asdict(failure), "rung": rung, "history": packet.history[-3:],
                   "failing_stage": bisect_stage(failure.details.get("failing", [])) if failure.cls == "no_lock" else None,
                   "requirements": packet.requirements}
        resp = self.ask("Diagnose the failure: root cause, lesson tag, route (builder|spec|split|escalate) and a targeted fix task.",
                        payload, packet)
        route = resp.get("route", "builder")
        if route not in ("builder", "spec", "split", "escalate"):
            route = "builder"
        if failure.cls == "spec_disagree":
            route = "spec"
        return Diagnosis(resp.get("root_cause", "unknown"), str(resp.get("lesson_tag", "")).upper(),
                         route, resp.get("fix_task", failure.summary), resp.get("spec_question", ""),
                         resp.get("children") or [])
