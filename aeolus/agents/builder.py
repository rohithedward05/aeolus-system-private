from __future__ import annotations

import hashlib
import json

from ..guards import validate_patch
from ..models import AgentError
from .base import Agent

AREAS = {
    "signals": "DSP/signal synthesis: NCOs, codes, front end, quantisation.",
    "sky": "Physics: ephemeris, geometry, visibility, atmosphere, channel, antenna, link budget.",
    "gateway": "Protocols: SigMF, raw IQ, ZMQ, TCP, VITA 49, SoapySDR, pipes.",
    "service": "Control API, process supervision, licence, audit.",
    "store": "Run bundles, catalogue, recipes. ",
    "dataset": "Campaigns, labels, splits, dataset cards.",
    "workbench": "Analysers, detectors, scoring, reports.",
    "desktop": "PySide6 Desktop application and workspaces.",
    "protocol": "GPS/NavIC codes and navigation messages to the ICD.",
    "receiver": "Reference receiver (acquisition, tracking, PVT).",
    "interference": "Interference waveform families and fixed deception library.",
}


class Builder(Agent):
    role = "builder"

    def run(self, packet, feedback: str | None, variant: int = 0, tasks=None, overlay=None):
        """tasks/overlay: used when the Debugger decomposed the ticket into subtasks built cumulatively."""
        t, rt = packet.ticket, self.rt
        tasks = tasks if tasks is not None else packet.tasks
        scope = sorted({p for task in tasks for p in task.get("paths", [])} | set(t.paths))
        prefixes = tuple(set(t.modules) | {s.rsplit("/", 1)[0] + "/" for s in scope if "/" in s})
        existing = rt.repo.snapshot(prefixes=prefixes or ("",), max_bytes=200_000)
        for k, v in (overlay or {}).items():
            existing.pop(k, None) if v is None else existing.__setitem__(k, v)
        oracle_tests = {n: rt.oracle.read(n) for n in packet.acceptance if n in rt.oracle.names()}
        kats = {n: rt.oracle.read(n) for n in rt.oracle.names() if n.startswith("kat_")}
        from ..repomap import generate_repo_map
        repo_map = generate_repo_map(rt.repo.root, target_prefixes=prefixes, max_chars=25_000)
        payload = {"specialist": f"{t.area}: {AREAS.get(t.area, '')}", "title": t.title,
                   "description": t.description, "tasks": tasks, "interface": packet.interface,
                   "requirements": packet.requirements, "oracle_read_only": oracle_tests,
                   "kat_read_only": kats, "existing_files": existing,
                   "repo_map": repo_map,
                   "feedback": feedback, "previous_failures": packet.history[-3:],
                   "regression_test_required": bool(packet.history)}
        instr = "Implement the tasks. Return the full content of every file you create or change."
        if variant:
            instr += " Previous approaches failed: choose a materially different approach."
        resp = self.ask(instr, payload, packet, variant=variant)
        patch = resp.get("patch")
        if not isinstance(patch, dict) or not patch:
            raise AgentError("builder: empty or malformed patch")

        from ..diffs import apply_file_patch, PatchError
        resolved_patch = {}
        for rel, val in patch.items():
            if not isinstance(rel, str):
                raise AgentError(f"builder: patch path must be a string, got {type(rel).__name__}")
            orig = existing.get(rel)
            try:
                resolved_content = apply_file_patch(orig, val)
                resolved_patch[rel] = resolved_content
            except PatchError as pe:
                raise AgentError(f"builder: failed to apply patch to {rel}: {pe}")

        problems = validate_patch(resolved_patch)
        if problems:
            rt.ledger.append("path_violation", self.role, t.id, problems=problems)
            raise AgentError("builder: " + "; ".join(problems))

        packet.patch = resolved_patch
        digest = hashlib.sha256(json.dumps(resolved_patch, sort_keys=True).encode()).hexdigest()
        rt.ledger.append("patch", self.role, t.id, files=sorted(resolved_patch), digest=digest[:16],
                         variant=variant, self_report=resp.get("self_report"))
        return patch, digest
