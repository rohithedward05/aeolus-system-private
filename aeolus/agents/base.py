from __future__ import annotations

import hashlib
import json

from ..llm import extract_json
from ..models import AgentError

COMMON = ("You are one agent in AEOLUS, the autonomous build system for PhantomLayer Research "
          "(GNSS interference/spoofing research simulator: GPS L1 C/A and NavIC L5). "
          "Charter red lines: the software transmits nothing; no hardware output; no telemetry or cloud calls; "
          "deception only from fixed library profiles; no adaptive attacker models; network streaming off by default. "
          "Implement only what the public specification defines; if it is silent, report a spec gap, never guess. "
          "Reply with ONE JSON object and nothing else.")

CHARTERS = {
    "marshal": COMMON + " Role: Marshal. Order tickets (engine before Desktop), pick parallelism, declare release candidates. Never write code or judge correctness.",
    "spec_analyst": COMMON + " Role: Spec Analyst. From the specification excerpts ONLY, derive requirement IDs, acceptance tests and known-answer values. "
        'Schema: {"requirements":[{"id":"REQ-...","clause":"...","text":"...","tests":["test_x.py"]}],'
        '"oracle":{"test_x.py":"<python source>","kat_x.json":"<json: {\\"question\\":..., \\"answers\\":{...}}>"},'
        '"spec_gaps":[{"clause":"...","note":"..."}]}. Test files use plain assert functions named test_*; '
        "include each ticket exit tag in some test function name (e.g. test_exit_codes_...). "
        "IMPORTANT: requirements[].tests must be exact test filenames defined in the oracle dictionary ending in .py (e.g. 'test_x.py').",
    "architect": COMMON + " Role: Architect. Define interface changes, module boundaries, process placement and task breakdown. "
        "Never link GPL code into the engine; LGPL only unmodified and dynamic. "
        'Schema: {"interface":{...},"tasks":[{"id":"T1","area":"signals","paths":["..."],"description":"..."}],'
        '"breaks_decided":false,"decided_item":"","breaking_schema":false,"api_version_bump":false,"notes":""}.',
    "builder": COMMON + " Role: Builder (specialist per area). Implement the task so the acceptance tests pass. You cannot edit the oracle, "
        "lower tolerances, or add dependencies without review. After a failure, add a regression test under tests/. "
        'Schema: {"patch":{"relative/path.py":"<full file content or null to delete>"},"self_report":{"changed":"...","assumed":"..."}}.',
    "checker": COMMON + " Role: Checker (independent). Derive known-answer values from the spec alone. "
        'Schema: {"answers":{...}}.',
    "reviewer": COMMON + " Role: Reviewer. Code quality, security, compiled-core friendliness. "
        'Schema: {"approve":true,"changes":["..."],"notes":""}.',
    "performance": COMMON + " Role: Performance Engineer. Choose among gpu_batching, polynomials, compiled_kernels from the profile. "
        'Schema: {"strategy":"gpu_batching|polynomials|compiled_kernels","task":"..."}.',
    "debugger": COMMON + " Role: Debugger/Triage. Find the root cause, choose the route. "
        'Schema: {"root_cause":"...","lesson_tag":"UPPER_SNAKE","route":"builder|spec|split|escalate","fix_task":"...",'
        '"spec_question":"","children":[{"title":"...","description":"...","paths":["..."]}]}.',
    "retro": COMMON + " Role: Retrospective. Turn recurring failure causes into concise rules for a tunable role. "
        'Schema: {"rules":[{"role":"builder","tag":"UPPER_SNAKE","text":"..."}]}.',
}


class Agent:
    role = ""

    def __init__(self, rt):
        self.rt = rt
        self.last_raw_reply = ""

    def ask(self, instruction: str, payload: dict, packet=None, variant: int = 0) -> dict:
        system = self.rt.playbooks.text(self.role)
        tid = packet.ticket.id if packet else payload.get("ticket")
        body = {"instruction": instruction, "ticket": tid, "variant": variant, **payload}
        user = json.dumps(body, default=str)
        last = None
        for _ in range(2):
            r = self.rt.llm.complete(self.role, system, user)
            self.last_raw_reply = getattr(r, "text", "")
            if packet is not None:
                packet.artefacts[f"raw_reply_{self.role}"] = self.last_raw_reply
            usd = 0.0
            if getattr(self.rt, "cost", None) is not None:
                from ..cost import BudgetExceededError, KillSwitchTriggeredError
                try:
                    usd = self.rt.cost.record_usage(
                        ticket=tid or "unknown",
                        role=self.role,
                        provider=getattr(r, "provider", "") or getattr(self.rt.llm, "provider", "unknown"),
                        model=getattr(r, "model", "") or getattr(self.rt.llm, "model", "unknown"),
                        tokens=r.tokens
                    )
                except (BudgetExceededError, KillSwitchTriggeredError) as cost_err:
                    raise park(self.rt, tid or "system", "spend", f"Spend limit reached: {cost_err}",
                               str(cost_err), "Raise spend limits in config or disable kill switch", "ticket stays parked")
            if packet:
                packet.budget.charge(r.tokens, usd)
            try:
                data = extract_json(r.text)
                self.rt.ledger.append("llm_call", self.role, tid, tokens=r.tokens, usd=usd,
                                      provider=getattr(r, "provider", ""), model=getattr(r, "model", ""),
                                      prompt_sha=hashlib.sha256(user.encode()).hexdigest()[:16],
                                      playbook_v=self.rt.playbooks.version(self.role))
                return data
            except ValueError as e:
                last = e
                body["instruction"] = instruction + " (Your previous reply was not valid JSON. Reply with JSON only.)"
                user = json.dumps(body, default=str)
        raise AgentError(f"{self.role}: unparseable reply ({last})")


def park(rt, ticket_id, kind, title, detail, recommendation, default, blocks=None, status="parked"):
    """Queue something for the founder and return a Stop for the pipeline to raise."""
    from ..models import Stop, TicketResult
    item = rt.queue.add(kind, ticket_id, title, detail, recommendation, default, blocks)
    rt.ledger.append("parked", "marshal", ticket_id, queue_id=item.id, queue_kind=kind, title=title)
    return Stop(TicketResult(status, note=f"{kind}: {title}"))
