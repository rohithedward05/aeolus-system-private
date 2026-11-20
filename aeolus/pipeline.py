"""Ticket state machine: Spec -> Architect -> [Builder -> Guardian||Checker -> Reviewer -> Performance -> merge]
with the retry ladder, failure routing, watchdog halts and auto-revert."""
from __future__ import annotations

import hashlib
import json
import traceback
from concurrent.futures import ThreadPoolExecutor

from .agents.architect import Architect
from .agents.base import park
from .agents.builder import Builder
from .agents.checker import Checker
from .agents.debugger import Debugger
from .agents.guardian import Guardian
from .agents.performance import Performance
from .agents.retro import Retro
from .agents.reviewer import Reviewer
from .agents.spec_analyst import SpecAnalyst
from .improve import CaseResult
from .llm import LLMError, LLMAuthError
from .models import (AgentError, Budget, FC, Failure, HARD_CLASSES, MERGED, PENDING, Stop,
                     Ticket, TicketResult, WorkPacket)

HARD_KIND = {FC.REDLINE: "redline", FC.LICENSE: "license", FC.ORACLE_TAMPER: "redline"}


class Pipeline:
    def __init__(self, rt):
        self.rt = rt
        self.spec, self.arch, self.builder = SpecAnalyst(rt), Architect(rt), Builder(rt)
        self.checker, self.reviewer, self.perf = Checker(rt), Reviewer(rt), Performance(rt)
        self.debugger, self.guardian, self.retro = Debugger(rt), Guardian(rt), Retro(rt)

    def _run_stage_with_retry(self, stage_name: str, fn, packet: WorkPacket, max_retries: int = 2):
        t, rt = packet.ticket, self.rt
        last_error = None
        for attempt in range(max_retries + 1):
            try:
                fn(last_error)
                return
            except AgentError as e:
                last_error = str(e)
                if attempt < max_retries:
                    rt.ledger.append(f"{stage_name}_retry", stage_name, t.id,
                                     attempt=attempt + 1, error=str(e))
                else:
                    rt.ledger.append(f"{stage_name}_failed", stage_name, t.id,
                                     error=str(e), retries=max_retries)
                    raise park(rt, t.id, "spec_gap" if stage_name == "spec" else "arch_gap",
                               f"{t.id}: {stage_name} failed after {max_retries} retries",
                               f"AgentError: {e}",
                               f"Inspect the {stage_name} agent prompt or specification",
                               "ticket stays parked")

    # ------------------------------------------------------------------ ticket
    def run_ticket(self, ticket: Ticket) -> TicketResult:
        rt = self.rt
        packet = WorkPacket(ticket, Budget(rt.cfg.ticket_tokens, rt.cfg.max_failures, rt.cfg.ticket_wall_s))
        rt.ledger.append("ticket_opened", "marshal", ticket.id, release=ticket.release, deps=ticket.deps)
        rt.watchdog.watch(ticket.id, packet.budget)

        wt_mgr = None
        if getattr(rt.cfg, "git_mode", False):
            from .git_integration import GitWorktreeManager, check_clean_tree
            check_clean_tree(rt.repo.root)
            wt_mgr = GitWorktreeManager(rt.repo.root, ticket.id)
            wt_mgr.create()
            packet.artefacts["git_worktree"] = wt_mgr

        res = None
        try:
            self._run_stage_with_retry("spec", lambda err=None: self.spec.run(packet, error_feedback=err), packet)
            self.checker.audit_oracle(packet)
            self._run_stage_with_retry("architect", lambda err=None: self.arch.run(packet, error_feedback=err), packet)
            res = self.build_loop(packet)
        except Stop as s:
            res = s.result
        except LLMAuthError as e:
            rt.ledger.append("llm_auth_failed", "marshal", ticket.id, error=str(e))
            res = TicketResult("failed", note=f"API key rejected: {e}")
        except LLMError as e:
            rt.ledger.append("llm_unavailable", "marshal", ticket.id, error=str(e))
            res = TicketResult("deferred", note=f"LLM unavailable: {e}")
        except Exception as e:                      # never let one ticket take down the run
            rt.ledger.append("agent_crash", "marshal", ticket.id, error=repr(e), trace=traceback.format_exc()[-1500:])
            try:
                raise park(rt, ticket.id, "stuck", f"{ticket.id}: unexpected agent error",
                           f"{type(e).__name__}: {e}", "Inspect the ledger; approve to retry", "ticket stays parked")
            except Stop as s:
                res = s.result
        finally:
            rt.watchdog.unwatch(ticket.id)
            if wt_mgr:
                if not res or res.status != MERGED:
                    wt_mgr.cleanup(remove_branch=True)
        res.attempts, res.tokens, res.wall_s = ticket.attempts, packet.budget.used_tokens, packet.budget.elapsed()
        rt.ledger.append("ticket_closed", "marshal", ticket.id, status=res.status, attempts=res.attempts,
                         tokens=res.tokens, note=res.note)
        if res.status != "deferred":
            try:
                self.retro.after_ticket(packet, res)
            except Exception as e:
                rt.ledger.append("retro_error", "retro", ticket.id, error=repr(e))
        return res

    # -------------------------------------------------------------- build loop
    def build_loop(self, packet: WorkPacket) -> TicketResult:
        t, rt = packet.ticket, self.rt
        if "base" not in packet.artefacts:
            packet.artefacts["base"] = rt.repo.snapshot(prefixes=tuple(t.modules) + ("contracts/",) if t.modules else (),
                                                        max_bytes=500_000)
        feedback, variant, failures, env_fails, halts, subtasks = None, 0, 0, 0, 0, None
        while True:
            reason = rt.watchdog.halted(t.id) or packet.budget.exhausted()
            if reason:
                halts += 1
                if halts >= 2:
                    raise park(rt, t.id, "stuck", f"{t.id}: halted twice by watchdog", reason,
                               "Split the ticket by hand or raise its budget", "ticket stays parked")
                packet.budget = Budget(rt.cfg.ticket_tokens, rt.cfg.max_failures, rt.cfg.ticket_wall_s)
                rt.watchdog.watch(t.id, packet.budget)
                diag = self.debugger.run(packet, Failure(FC.BUDGET, "watchdog", reason), 3)
                subtasks = diag.children or None
                feedback = f"Previous attempt halted ({reason}). Work in smaller steps. {diag.fix_task}"
                variant = 1
                rt.ledger.append("requeue_smaller", "marshal", t.id, reason=reason, subtasks=len(subtasks or []))
                continue
            t.attempts += 1
            rt.watchdog.beat(t.id, "attempt")
            failure = self._attempt(packet, feedback, variant, subtasks)
            if failure is None:
                return TicketResult(MERGED, note="merged")
            packet.history.append({"attempt": t.attempts, "class": failure.cls, "summary": failure.summary[:300]})
            if failure.cls in HARD_CLASSES:
                raise park(rt, t.id, HARD_KIND[failure.cls], f"{t.id}: {failure.cls} block", failure.summary,
                           "Reject the ticket unless the Charter itself should change", "hard block, no retry; other work continues")
            if failure.cls == FC.BUDGET:
                continue                                    # watchdog halt is handled at loop top
            if failure.cls == FC.ENV:
                env_fails += 1
                if env_fails >= 2:
                    raise park(rt, t.id, "stuck", f"{t.id}: environment failure", failure.summary + "\n" + failure.log[-500:],
                               "Check the sandbox/toolchain; approve to retry", "ticket stays parked")
                continue                                    # rebuilds a fresh sandbox next attempt
            failures += 1
            if failures >= packet.budget.retries:
                raise park(rt, t.id, "stuck", f"{t.id}: retry ladder exhausted after {failures} failures",
                           f"Last failure [{failure.cls}]: {failure.summary[:400]}",
                           "Review the ledger; approve to retry with fresh budget", "ticket stays parked")
            diag = self.debugger.run(packet, failure, failures)
            rt.ledger.append("failure", "debugger", t.id, cls=failure.cls, stage=failure.stage, root_cause=diag.root_cause,
                             tag=diag.tag, route=diag.route, attempt=t.attempts, rung=failures)
            if failure.cls == FC.FLAKY:
                rt.ledger.append("determinism_bug", "checker", t.id, tests=failure.details.get("flaky"))
            if diag.route == "escalate":
                raise park(rt, t.id, "stuck", f"{t.id}: debugger escalated", diag.root_cause, "Decide by hand", "ticket stays parked")
            if diag.route == "spec":
                r = self.spec.reread(packet, diag.spec_question or failure.summary, failure.details.get("failing", []))
                if r.get("verdict") == "unclear":
                    raise park(rt, t.id, "spec_gap", f"{t.id}: spec unclear for failing test",
                               r.get("note", ""), "Clarify the clause", "ticket stays parked")
                if r.get("verdict") == "oracle_wrong":
                    self.checker.audit_oracle(packet)
            subtasks = (diag.children or None) if (diag.route == "split" or failures == 3) else None
            variant = 1 if failures >= 2 else 0               # rung 2: different approach
            feedback = f"{failure.cls}: {failure.summary}\nDiagnosis: {diag.root_cause}\nFix: {diag.fix_task}\n{failure.log[-1500:]}"

    # ----------------------------------------------------------------- attempt
    def _attempt(self, packet, feedback, variant, subtasks) -> Failure | None:
        t, rt = packet.ticket, self.rt
        try:
            patch = {}
            if subtasks:
                for st in subtasks:
                    p, _ = self.builder.run(packet, feedback, variant, tasks=[st], overlay=patch)
                    patch.update(p)
            else:
                patch, _ = self.builder.run(packet, feedback, variant)
        except AgentError as e:
            return Failure(FC.REVIEW, "builder", str(e))
        digest = hashlib.sha256(json.dumps(patch, sort_keys=True).encode()).hexdigest()
        if rt.watchdog.note_patch(t.id, digest):
            return Failure(FC.BUDGET, "watchdog", "identical diff produced repeatedly")
        version = rt.repo.version
        with ThreadPoolExecutor(2) as ex:                  # Guardian || Checker
            gf = ex.submit(self.guardian.run, patch, t.id)
            cf = ex.submit(self.checker.run, patch, packet.acceptance, t.id)
            g, v = gf.result(), cf.result()
        if g:                                               # the Guardian beats everyone
            return g
        if not v.passed:
            return Failure(v.cls, "checker", v.summary, {"failing": v.failing, "flaky": v.flaky}, v.log)
        if packet.history and not any(p.startswith("tests/") and c for p, c in patch.items()):
            return Failure(FC.REVIEW, "pipeline", "a fix after a failure must add a regression test under tests/")
        f = self.reviewer.run(patch, packet) or self.perf.run(patch, packet)
        if f:
            return f
        return self._merge(packet, patch, version)

    def _merge(self, packet, patch, checked_version) -> Failure | None:
        t, rt = packet.ticket, self.rt
        with rt.repo.lock:                                  # merges are serialised
            stale = rt.repo.version != checked_version

            wt_mgr = packet.artefacts.get("git_worktree")
            if wt_mgr and wt_mgr.worktree_dir.exists():
                for rel, raw_content in patch.items():
                    target_p = wt_mgr.worktree_dir / rel
                    target_p.parent.mkdir(parents=True, exist_ok=True)
                    if raw_content is None:
                        if target_p.exists():
                            target_p.unlink()
                    else:
                        target_p.write_text(raw_content, encoding="utf-8")
                wt_mgr.commit_and_merge(f"Ticket {t.id}: {t.title}")

            inverse = rt.repo.apply(patch)
            if stale:                                       # dev moved since we checked: re-verify the merged tree
                v = self.checker.run({}, packet.acceptance, t.id, label="post-merge")
                if not v.passed:
                    rt.repo.revert(inverse)
                    rt.ledger.append("auto_revert", "marshal", t.id, reason=v.summary)
                    return Failure(FC.REGRESSION, "merge", f"post-merge gate failed, change reverted: {v.summary}",
                                   {"failing": v.failing}, v.log)
            rt.ledger.append("code_merged", "marshal", t.id, files=sorted(patch), version=rt.repo.version)
        return None

    # ------------------------------------------------------------------ replay
    def run_case(self, case: dict) -> CaseResult:
        """Replay a stored ticket from the builder stage (used by the self-improvement gate)."""
        rt = self.rt
        rt.repo.apply(case["base_files"])
        for n, c in case["oracle"].items():
            rt.oracle.write("spec_analyst", n, c, case["ticket"]["id"] if n.startswith("test_") else None)
        t = Ticket.from_dict(case["ticket"])
        t.attempts, t.requires_founder, t.deps = 0, [], []
        packet = WorkPacket(t, Budget(rt.cfg.ticket_tokens, rt.cfg.max_failures, rt.cfg.ticket_wall_s),
                            requirements=case["requirements"], acceptance=case["acceptance"],
                            interface=case["interface"], tasks=case["tasks"])
        rt.watchdog.watch(t.id, packet.budget)
        try:
            res = self.build_loop(packet)
        except Stop as s:
            res = s.result
        except Exception:
            res = TicketResult("failed")
        return CaseResult(t.id, res.status == MERGED, t.attempts)
