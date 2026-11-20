from __future__ import annotations

import hashlib
import json
import re

from ..models import AgentError
from .base import Agent, park


class SpecAnalyst(Agent):
    role = "spec_analyst"

    def run(self, packet, error_feedback: str | None = None) -> None:
        t, rt = packet.ticket, self.rt
        specs = rt.specs_for(t.spec_refs, ticket=t)

        # Citing and presence verification for referenced specs
        if t.spec_refs:
            for ref in t.spec_refs:
                stem = ref.replace(":", " ").replace("§", " ").split()[0] if ref.strip() else ""
                if not any(k.startswith(stem) for k in specs):
                    raise park(rt, t.id, "spec_missing", f"Specification missing or too small for {t.id} ({ref})",
                               f"Referenced spec '{ref}' was not found in specs/ or is smaller than 20 KB. Stubs are not permitted.",
                               f"Add the specification via: aeolus specs add <pdf|txt> --name {stem}",
                               "ticket stays parked")

        prompt_instruction = (
            "Derive requirement IDs, acceptance tests and known-answer values from the specification excerpts only. "
            "You MUST cite the exact page and section (e.g. 'IS-GPS-200N Section 3.3.2, Page 15') in each requirement clause. "
            "Requirement tests must accept only exact oracle filenames or name+'.py'. "
            "If any requirement derives values from a flagged table (such as Table 3-Ia), you MUST include 'table_unverified': true unless independently verifiable. "
            "If any requirement derives values from a section marked as symbols_lost, you MUST include 'symbols_unverified': true."
        )
        if error_feedback:
            prompt_instruction = f"PREVIOUS ATTEMPT FAILED WITH ERROR:\n{error_feedback}\nYou must correct your output to resolve this exact error.\n\n" + prompt_instruction

        ask_payload = {
            "title": t.title, "description": t.description, "spec_refs": t.spec_refs,
            "exit_tags": t.exit_tags, "specs": specs
        }
        if error_feedback:
            ask_payload["previous_attempt_error"] = error_feedback

        resp = self.ask(prompt_instruction, ask_payload, packet)
        reqs, oracle, gaps = resp.get("requirements") or [], resp.get("oracle") or {}, resp.get("spec_gaps") or []
        ids = [r.get("id") for r in reqs]
        if len(set(ids)) != len(ids) or not all(isinstance(i, str) and i.startswith("REQ-") for i in ids):
            raise AgentError("spec_analyst: requirement ids must be unique and start with REQ-")
        bad = [n for n in oracle if not rt.oracle.valid_name(n)]
        if bad:
            raise AgentError(f"spec_analyst: invalid oracle names {bad}")

        def validate_requirement_tests(requirements, oracle_dict):
            valid_names = set(oracle_dict.keys()) | set(rt.oracle.names())
            normalized_reqs = []
            for r in requirements:
                r_copy = dict(r)
                norm_tests = []
                for tst in r.get("tests", []):
                    if tst in valid_names:
                        norm_tests.append(tst)
                    elif (tst + ".py") in valid_names:
                        norm_tests.append(tst + ".py")
                    else:
                        return False, r.get("id"), tst, None
                r_copy["tests"] = norm_tests
                normalized_reqs.append(r_copy)
            return True, None, None, normalized_reqs

        valid, bad_req, bad_tst, normalized = validate_requirement_tests(reqs, oracle)
        if not valid:
            # Re-ask the model once with the exact error and list of valid oracle names
            valid_names_list = sorted(set(oracle.keys()) | set(rt.oracle.names()))
            err_msg = (f"Requirement {bad_req} cites unknown test '{bad_tst}'. "
                       f"Valid oracle test names are: {valid_names_list}. Accept only exact oracle filenames or name+'.py'.")
            reask_resp = self.ask(f"Correction required: {err_msg} Return corrected requirements and oracle.",
                                  {"title": t.title, "spec_refs": t.spec_refs, "oracle_names": valid_names_list,
                                   "previous_requirements": reqs, "oracle": oracle}, packet)
            reqs = reask_resp.get("requirements") or []
            if "oracle" in reask_resp:
                oracle.update(reask_resp.get("oracle") or {})
            valid, bad_req, bad_tst, normalized = validate_requirement_tests(reqs, oracle)
            if not valid:
                raise park(rt, t.id, "spec_gap", f"Invalid test citation in requirement: {bad_tst}",
                           f"Requirement {bad_req} cites unknown test '{bad_tst}'. Valid oracle names: {valid_names_list}.",
                           "Fix requirement-to-test traceability manually", "ticket stays parked")
        reqs = normalized

        def validate_requirement_citations(requirements):
            d = rt.cfg.project / "specs"
            indexes = {}
            for ref in (t.spec_refs or []):
                stem = ref.replace(":", " ").replace("§", " ").split()[0] if ref.strip() else ""
                for idx_file in d.glob(f"*{stem}*.index.json"):
                    try:
                        indexes[stem] = json.loads(idx_file.read_text(encoding="utf-8"))
                    except Exception:
                        pass

            if not indexes:
                return True, None, None

            for r in requirements:
                clause = str(r.get("clause", "")).strip()
                matched_spec = None
                for spec_stem in indexes:
                    if spec_stem.lower() in clause.lower():
                        matched_spec = spec_stem
                        break
                if not matched_spec:
                    # If multiple specs or general citation
                    matched_spec = list(indexes.keys())[0]

                sec_match = re.search(r"(?:Section\s+)?([0-9]+(?:\.[0-9]+)+(?:\.[0-9]+)*|Table\s+[0-9]+-[A-Za-z0-9]+)", clause, re.I)
                page_match = re.search(r"Page\s+([0-9]+)", clause, re.I)

                if not sec_match:
                    return False, r.get("id"), f"Clause '{clause}' must cite a valid section number (e.g. Section 3.3.2.3 or Table 3-Ia)"
                if not page_match:
                    return False, r.get("id"), f"Clause '{clause}' must cite an exact page number (e.g. Page 15)"

                cited_sec = sec_match.group(1)
                cited_page = int(page_match.group(1))
                spec_index = indexes.get(matched_spec, [])

                valid_entry = any(
                    (entry.get("section", "").lower() == cited_sec.lower() or entry.get("section", "").lower().startswith(cited_sec.lower()))
                    and abs(entry.get("page", 0) - cited_page) <= 5
                    for entry in spec_index
                )
                if not valid_entry:
                    sample_valid = [f"Section {e['section']} (Page {e['page']})" for e in spec_index[:5]]
                    return False, r.get("id"), f"Citation '{clause}' cited section '{cited_sec}' or page '{cited_page}' which was not found in {matched_spec} index. Examples of valid sections: {sample_valid}"

            return True, None, None

        valid_cite, bad_req_id, cite_err = validate_requirement_citations(reqs)
        if not valid_cite:
            reask_resp = self.ask(
                f"Correction required: {cite_err}. Every requirement must cite an exact 'Spec Name Section X.Y, Page N' that exists in the specification index. Return corrected requirements.",
                {"title": t.title, "spec_refs": t.spec_refs, "previous_requirements": reqs, "oracle": oracle, "error": cite_err},
                packet
            )
            reqs = reask_resp.get("requirements") or []
            if "oracle" in reask_resp:
                oracle.update(reask_resp.get("oracle") or {})
            valid_cite, bad_req_id, cite_err = validate_requirement_citations(reqs)
            if not valid_cite:
                raise park(rt, t.id, "spec_gap", f"Invalid specification citation in requirement: {bad_req_id}",
                           f"Requirement {bad_req_id}: {cite_err}",
                           "Provide accurate specification section and page citations", "ticket stays parked")

        from ..specs import validate_flagged_table_requirements, validate_symbols_lost_requirements
        spec_text_for_check = None
        for ref_name, s_content in (specs or {}).items():
            if any(r.replace(":", " ").split()[0] in ref_name for r in (t.spec_refs or [])):
                spec_text_for_check = s_content
                break
        if not spec_text_for_check and specs:
            spec_text_for_check = "\n".join(specs.values())

        valid_tbl, tbl_err, must_park, park_reason = validate_flagged_table_requirements(reqs, oracle=oracle, spec_text=spec_text_for_check)
        if not valid_tbl:
            raise AgentError(f"spec_analyst: {tbl_err}")
        if must_park:
            raise park(rt, t.id, "table_unverified", f"Table value unverified for {t.id}",
                       park_reason, "Spot-check table values against ICD source", "ticket stays parked", blocks=[t.id])

        valid_sym, sym_err, must_park_sym, park_reason_sym = validate_symbols_lost_requirements(
            reqs, spec_text=spec_text_for_check, rt=rt, ticket=t
        )
        if not valid_sym:
            raise AgentError(f"spec_analyst: {sym_err}")
        if must_park_sym:
            raise park(rt, t.id, "symbols_unverified", f"Symbols unverified for {t.id}",
                       park_reason_sym, "Spot-check symbols against authoritative ICD", "ticket stays parked", blocks=[t.id])
        for g in gaps:
            rt.ledger.append("spec_gap", self.role, t.id, **g)
            rt.queue.add("spec_gap", t.id, f"Spec gap: {g.get('clause', '?')}", g.get("note", ""),
                         "Clarify the clause, or accept 'not implemented'", "gap stays unimplemented",
                         blocks=[] if reqs else [t.id])
        if not reqs:
            raise park(rt, t.id, "spec_gap", f"No implementable requirements for {t.id}",
                       "The public specification is silent; nothing was implemented (no guessing).",
                       "Provide the missing spec text or drop the ticket", "ticket stays parked")
        kat_before = sum(1 for w in rt.oracle._load()["writes"] if w["name"].startswith("kat_"))
        for name, content in oracle.items():
            rt.oracle.write(self.role, name, content, t.id)
            if hasattr(self, "last_raw_reply"):
                packet.artefacts[f"raw_reply_{name}"] = self.last_raw_reply
            if name.startswith("kat_") and kat_before < rt.cfg.spot_check_first:
                kat_before += 1
                rt.queue.add("oracle_spot_check", t.id, f"Spot-check {name}",
                             "First known-answer values written by the Spec Analyst; a mistake here propagates everywhere.",
                             "Compare against the ICD table", "accepted as written", blocks=[])
        for r in reqs:
            rt.ledger.append("requirement", self.role, t.id, id=r["id"], clause=r.get("clause"),
                             text=r.get("text"), tests=r.get("tests", []))
        packet.requirements = reqs
        packet.acceptance = sorted({n for n in oracle if n.startswith("test_")} |
                                   {x for r in reqs for x in r.get("tests", []) if x.startswith("test_")})
        rt.ledger.append("oracle_written", self.role, t.id, files=sorted(oracle),
                         manifest=rt.oracle.manifest_hash())

    def reread(self, packet, question: str, failing: list) -> dict:
        t, rt = packet.ticket, self.rt
        resp = self.ask("A test and the implementation disagree. Re-read the clause and decide who is wrong.",
                        {"question": question, "failing": failing, "requirements": packet.requirements,
                         "specs": rt.specs_for(t.spec_refs)}, packet)
        verdict = resp.get("verdict", "unclear")
        if verdict == "oracle_wrong":
            for name, content in (resp.get("updated_oracle") or {}).items():
                rt.oracle.write(self.role, name, content, t.id)
        rt.ledger.append("spec_reread", self.role, t.id, verdict=verdict, note=resp.get("note", ""))
        return resp
