"""Independent Checker. Deterministic: runs oracle + unit suites in a sandbox.
Never sees builder reasoning (it receives only the patch, requirements, acceptance list)."""
from __future__ import annotations

import hashlib
import json

from ..models import FC, Verdict
from ..sandbox import Sandbox
from .base import Agent, park


def find_first_diff(spec_val, checker_val):
    """Finds the first differing item between spec analyst and checker values."""
    if isinstance(spec_val, dict) and isinstance(checker_val, dict):
        all_keys = list(spec_val.keys())
        for k in checker_val.keys():
            if k not in all_keys:
                all_keys.append(k)
        for k in all_keys:
            if k not in spec_val:
                return (str(k), "<missing>", checker_val[k])
            if k not in checker_val:
                return (str(k), spec_val[k], "<missing>")
            if spec_val[k] != checker_val[k]:
                if isinstance(spec_val[k], (dict, list, tuple)) and isinstance(checker_val[k], (dict, list, tuple)):
                    sub = find_first_diff(spec_val[k], checker_val[k])
                    if sub is not None:
                        sub_idx, s_v, c_v = sub
                        sep = "" if str(sub_idx).startswith("[") else "."
                        return (f"{k}{sep}{sub_idx}", s_v, c_v)
                return (str(k), spec_val[k], checker_val[k])
        return None
    elif isinstance(spec_val, (list, tuple)) and isinstance(checker_val, (list, tuple)):
        max_len = max(len(spec_val), len(checker_val))
        for i in range(max_len):
            if i >= len(spec_val):
                return (f"[{i}]", "<missing>", checker_val[i])
            if i >= len(checker_val):
                return (f"[{i}]", spec_val[i], "<missing>")
            if spec_val[i] != checker_val[i]:
                if isinstance(spec_val[i], (dict, list, tuple)) and isinstance(checker_val[i], (dict, list, tuple)):
                    sub = find_first_diff(spec_val[i], checker_val[i])
                    if sub is not None:
                        sub_idx, s_v, c_v = sub
                        sep = "" if str(sub_idx).startswith("[") else "."
                        return (f"[{i}]{sep}{sub_idx}", s_v, c_v)
                return (f"[{i}]", spec_val[i], checker_val[i])
        return None
    else:
        if spec_val != checker_val:
            return (0, spec_val, checker_val)
        return None


def print_oracle_disagreement(file_name, spec_val, checker_val,
                              diff_idx, s_diff, c_diff,
                              spec_raw, checker_raw):
    """Formats and prints oracle disagreement with truncated, redacted raw model replies."""
    from ..llm import redact_secrets
    spec_redacted = redact_secrets(spec_raw)[:2000]
    checker_redacted = redact_secrets(checker_raw)[:2000]

    print("\n" + "=" * 65)
    print(" ORACLE DISAGREEMENT")
    print("=" * 65)
    print(f"File:                          {file_name}")
    print(f"Spec Analyst's value(s):       {json.dumps(spec_val, indent=2)}")
    print(f"Checker's re-derived value(s): {json.dumps(checker_val, indent=2)}")
    print(f"First differing item:          index={diff_idx!r}, Spec Analyst={s_diff!r}, Checker={c_diff!r}")
    print("\n--- Raw Model Reply: Spec Analyst (truncated to 2000 chars) ---")
    print(spec_redacted)
    print("\n--- Raw Model Reply: Checker (truncated to 2000 chars) ---")
    print(checker_redacted)
    print("=" * 65 + "\n")


def _failing(outcomes: dict) -> set[str]:
    return {k for k, v in outcomes.items() if v["outcome"] != "pass"}


class Checker(Agent):
    role = "checker"

    def _suite(self, sb: Sandbox, seed: str):
        o_res, o_run = sb.tests("oracle", "oracle", seed, self.rt.cfg.step_timeout_s)
        t_res, t_run = sb.tests("tests", "tests", seed, self.rt.cfg.step_timeout_s)
        return {**o_res, **t_res}, (o_run, t_run, o_res)

    def run(self, patch: dict, acceptance: list[str], ticket: str | None = None, label: str = "check") -> Verdict:
        rt, cfg = self.rt, self.rt.cfg
        problems = rt.oracle.verify()
        if problems:
            rt.ledger.append("oracle_tamper", self.role, ticket, problems=problems)
            return Verdict(False, FC.ORACLE_TAMPER, "oracle integrity check failed: " + "; ".join(problems[:3]))
        active = rt.ledger.merged_tickets() | ({ticket} if ticket else set())
        scope = rt.oracle.tests_for(active)              # own acceptance + regression suite of merged tickets
        sandbox_type = getattr(cfg, "sandbox", "subprocess")
        with Sandbox(rt.repo, rt.oracle, patch, cfg.test_runner, scope, sandbox_type=sandbox_type) as sb:
            out1, (o_run, t_run, o_res) = self._suite(sb, "0")
            if not out1:
                return self._done(ticket, label, Verdict(False, FC.ENV, "test runner produced no results",
                                                         log=(o_run.out + t_run.out)[-3000:]))
            if scope and not o_res:
                return self._done(ticket, label, Verdict(False, FC.ENV, "oracle suite produced no results", log=o_run.out[-3000:]))
            missing = [a for a in acceptance if not any(f"oracle.{a[:-3]}::" in k for k in out1)]
            if missing:
                return self._done(ticket, label, Verdict(False, FC.TEST_FAIL, f"acceptance tests not collected: {missing}",
                                                         failing=[{"id": m, "message": "not collected"} for m in missing]))
            fails1 = _failing(out1)
            runs = 1
            if not fails1:
                runs += 1
                fails2 = _failing(self._suite(sb, "1")[0])        # different hash seed: determinism
                if fails2:
                    return self._done(ticket, label, Verdict(False, FC.FLAKY, "result changed with hash seed (nondeterministic)",
                                                             flaky=sorted(fails2)), runs)
                return self._done(ticket, label, Verdict(True, summary=f"{len(out1)} tests passed, deterministic across {runs} runs",
                                                         stats={"tests": len(out1), "ids": sorted(out1)}), runs)
            consistent = True
            for i in range(cfg.flaky_reruns):
                runs += 1
                if _failing(self._suite(sb, str(i + 2))[0]) != fails1:
                    consistent = False
                    break
            failing = [{"id": k, "message": out1[k]["message"]} for k in sorted(fails1)]
            log = "\n".join(f"{f['id']}: {f['message']}" for f in failing)[:4000]
            if not consistent:
                return self._done(ticket, label, Verdict(False, FC.FLAKY, "failures not reproducible: determinism bug",
                                                         failing=failing, flaky=sorted(fails1), log=log), runs)
            cls = FC.NO_LOCK if any("stage_" in f["id"] for f in failing) else FC.TEST_FAIL
            return self._done(ticket, label, Verdict(False, cls, f"{len(fails1)} failing test(s)", failing=failing, log=log), runs)

    def _done(self, ticket, label, v: Verdict, runs: int = 1) -> Verdict:
        v.stats["runs"] = runs
        self.rt.ledger.append("test_run", self.role, ticket, label=label, passed=v.passed, cls=v.cls,
                              summary=v.summary, failing=[f["id"] for f in v.failing], runs=runs,
                              oracle=self.rt.oracle.manifest_hash()[:16])
        return v

    def audit_oracle(self, packet) -> None:
        """Independently re-derive a sample of known-answer values; disagreement -> founder."""
        rt, t = self.rt, packet.ticket

        # Independence verification: Warn loudly if Checker re-derivation uses the same provider/model as Spec Analyst
        import sys
        spec_client = getattr(rt.llm, "get_role_client", lambda r: rt.llm)("spec_analyst")
        checker_client = getattr(rt.llm, "get_role_client", lambda r: rt.llm)("checker")
        spec_info = (getattr(spec_client, "__class__", type(spec_client)).__name__, getattr(spec_client, "model", ""))
        checker_info = (getattr(checker_client, "__class__", type(checker_client)).__name__, getattr(checker_client, "model", ""))
        if spec_info == checker_info and not getattr(rt.cfg, "is_demo", False) and spec_info[0] != "ScriptedLLM":
            warning_msg = (
                f"[WARNING: INTEGRITY CONTROL VIOLATION] Checker re-derivation is using the SAME model "
                f"({checker_info[0]}:{checker_info[1]}) as the Spec Analyst! Checker independence is compromised. "
                f"Configure independent models via roles.checker=<provider>:<model> and roles.spec_analyst=<provider>:<model>."
            )
            print(f"\n{'!'*80}\n{warning_msg}\n{'!'*80}\n", file=sys.stderr)
            rt.ledger.append("independence_warning", self.role, t.id,
                             checker=f"{checker_info[0]}:{checker_info[1]}",
                             spec_analyst=f"{spec_info[0]}:{spec_info[1]}")

        specs = rt.specs_for(t.spec_refs)
        ticket_prefix = t.id.lower().replace("-", "_")
        ticket_kats = {name for r in packet.requirements for name in r.get("tests", []) if name.startswith("kat_")}
        if not ticket_kats:
            ticket_kats = {name for name in rt.oracle.names() if name.startswith("kat_") and ticket_prefix in name}
        if not ticket_kats and packet.artefacts.get("spec_oracle"):
            ticket_kats = {name for name in packet.artefacts["spec_oracle"] if name.startswith("kat_")}

        for name in sorted(ticket_kats):
            if int(hashlib.sha256(name.encode()).hexdigest()[:8], 16) % 100 >= rt.cfg.rederive_fraction * 100:
                continue
            kat = json.loads(rt.oracle.read(name))
            if "answers" not in kat:
                continue
            resp = self.ask("Independently derive the answers to this question from the specification only.",
                            {"question": kat.get("question") or "", "specs": specs,
                             "requirements": [{"id": r["id"], "text": r.get("text")} for r in packet.requirements]}, packet)
            ok = resp.get("answers") == kat.get("answers")
            rt.ledger.append("oracle_audit", self.role, t.id, file=name, agree=ok)
            if not ok:
                spec_answers = kat.get("answers")
                checker_answers = resp.get("answers")
                diff = find_first_diff(spec_answers, checker_answers)
                diff_idx, s_diff, c_diff = diff if diff else (0, spec_answers, checker_answers)

                spec_raw = packet.artefacts.get(f"raw_reply_{name}") or packet.artefacts.get("raw_reply_spec_analyst") or ""
                checker_raw = getattr(self, "last_raw_reply", "") or packet.artefacts.get("raw_reply_checker") or ""

                rt._disagreement_info = {
                    "file": name,
                    "spec_answers": spec_answers,
                    "checker_answers": checker_answers,
                    "diff_index": diff_idx,
                    "spec_diff": s_diff,
                    "checker_diff": c_diff,
                    "spec_raw": spec_raw,
                    "checker_raw": checker_raw,
                }

                if getattr(rt.cfg, "verbose", False):
                    print_oracle_disagreement(name, spec_answers, checker_answers,
                                              diff_idx, s_diff, c_diff, spec_raw, checker_raw)
                    rt._disagreement_printed = True

                detail = (
                    f"Oracle disagreement in {name}\n"
                    f"File: {name}\n"
                    f"Spec Analyst's value(s): {json.dumps(spec_answers)}\n"
                    f"Checker's re-derived value(s): {json.dumps(checker_answers)}\n"
                    f"First differing item: index={diff_idx!r}, Spec Analyst={s_diff!r}, Checker={c_diff!r}"
                )
                raise park(rt, t.id, "oracle_disagreement", f"Oracle disagreement in {name}",
                           detail,
                           "Compare both against the ICD; fix whichever is wrong", "ticket stays parked")
