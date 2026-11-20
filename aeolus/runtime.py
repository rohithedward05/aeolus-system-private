from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .improve import Calibration, Lessons, ReplayBench
from .ledger import Ledger
from .oracle import Oracle
from .playbook import Playbooks
from .queue import ParkedQueue
from .sandbox import Repo


@dataclass
class Runtime:
    cfg: Config
    llm: object
    ledger: Ledger
    oracle: Oracle
    repo: Repo
    queue: ParkedQueue
    playbooks: Playbooks
    lessons: Lessons
    bench: ReplayBench
    calib: Calibration
    watchdog: object
    cost: object = None

    @classmethod
    def build(cls, cfg: Config, llm) -> "Runtime":
        from .agents.base import CHARTERS
        from .agents.watchdog import Watchdog
        from .cost import CostTracker
        s = cfg.state
        ledger = Ledger(s / "ledger.jsonl")
        cost = CostTracker(s, max_run_usd=getattr(cfg, "max_run_usd", 25.0), max_day_usd=getattr(cfg, "max_day_usd", 100.0))
        return cls(cfg, llm, ledger, Oracle(s / "oracle"), Repo(cfg.project),
                   ParkedQueue(s / "queue.json"), Playbooks(s / "playbooks", CHARTERS),
                   Lessons(s / "lessons.jsonl"), ReplayBench(s / "bench", cfg.bench_max),
                   Calibration(s / "calibration.jsonl"), Watchdog(cfg.stall_s, ledger),
                   cost)

    def ephemeral(self, playbooks: Playbooks) -> "Runtime":
        """Throw-away runtime (fresh repo/oracle/ledger) used for replay evaluation."""
        from dataclasses import replace
        from .agents.watchdog import Watchdog
        from .cost import CostTracker
        tmp = Path(tempfile.mkdtemp(prefix="aeolus-replay-"))
        cfg = replace(self.cfg, project=tmp / "proj", state=tmp / "state")
        ledger = Ledger(tmp / "state" / "ledger.jsonl")
        cost = CostTracker(tmp / "state", max_run_usd=getattr(self.cfg, "max_run_usd", 25.0), max_day_usd=getattr(self.cfg, "max_day_usd", 100.0))
        return Runtime(cfg, self.llm, ledger, Oracle(tmp / "state" / "oracle"), Repo(tmp / "proj"),
                       ParkedQueue(tmp / "state" / "queue.json"), playbooks,
                       Lessons(tmp / "state" / "lessons.jsonl"), ReplayBench(tmp / "state" / "bench"),
                       Calibration(tmp / "state" / "calib.jsonl"), Watchdog(cfg.stall_s, ledger),
                       cost)

    def specs_for(self, refs: list[str], ticket=None, limit: int = 50_000) -> dict[str, str]:
        from .specs import is_valid_spec_file, wrap_flagged_table
        import json
        import re
        out = {}
        d = self.cfg.project / "specs"
        if not d.exists():
            return out

        query_terms = set()
        query_sections = set()
        if ticket:
            text_corpus = f"{ticket.id} {ticket.title} {ticket.description or ''} {' '.join(ticket.spec_refs or [])}".lower()
            query_sections = set(re.findall(r"\b[0-9]+(?:\.[0-9]+)+\b", text_corpus))
            query_terms = set(re.findall(r"\b[a-z0-9_]{3,}\b", text_corpus))

        for ref in refs:
            stem = ref.replace(":", " ").replace("§", " ").split()[0] if ref.strip() else ""
            if not stem:
                continue
            for f in sorted(d.glob("*")):
                if not (f.stem == stem or f.stem.startswith(stem + "-") or f.stem.startswith(stem + "_") or f.name.startswith(stem)):
                    continue
                if not f.is_file() or f.name.endswith(".meta.json") or f.name.endswith(".index.json"):
                    continue
                if not is_valid_spec_file(f, allow_demo_excerpt=True):
                    continue

                idx_file = d / f"{f.stem}.index.json"
                full_spec_text = f.read_text(encoding="utf-8", errors="replace")

                if not idx_file.is_file():
                    out[f.name] = wrap_flagged_table(full_spec_text[:limit], stem)
                    continue

                try:
                    index_data = json.loads(idx_file.read_text(encoding="utf-8"))
                except Exception:
                    out[f.name] = wrap_flagged_table(full_spec_text[:limit], stem)
                    continue

                pages = full_spec_text.split("\x0c") if "\x0c" in full_spec_text else full_spec_text.split("--- Page ")

                scored = []
                for entry in index_data:
                    score = 0
                    sec = entry.get("section", "")
                    kw = set(entry.get("keywords", []))

                    if sec in query_sections or any(sec.startswith(qs) for qs in query_sections):
                        score += 50
                    matches = kw.intersection(query_terms)
                    score += len(matches) * 5
                    scored.append((score, entry))

                scored.sort(key=lambda x: x[0], reverse=True)

                selected_sections = []
                for score, entry in scored:
                    if score > 0 or len(selected_sections) < 5:
                        selected_sections.append(entry)
                    if len(selected_sections) >= 12:
                        break

                parts = []
                total_len = 0
                for entry in selected_sections:
                    p_num = entry.get("page", 1)
                    sec_text = ""
                    if 1 <= p_num <= len(pages):
                        p_content = pages[p_num - 1]
                        sec_id = entry.get("section", "")
                        idx = p_content.find(sec_id)
                        if idx != -1:
                            sec_text = p_content[max(0, idx - 100):idx + 3000].strip()
                        else:
                            sec_text = p_content[:3000].strip()
                    else:
                        sec_text = full_spec_text[:2000]

                    sec_text = wrap_flagged_table(sec_text, entry.get("section", ""))

                    snippet = (
                        f"\n=== Spec: {entry.get('spec', stem)} | "
                        f"Section: {entry.get('section')} ({entry.get('title')}) | "
                        f"Page: {entry.get('page')} ===\n{sec_text}\n"
                    )
                    if total_len + len(snippet) > limit:
                        break
                    parts.append(snippet)
                    total_len += len(snippet)

                if parts:
                    out[f.name] = "\n".join(parts)
                else:
                    out[f.name] = wrap_flagged_table(full_spec_text[:limit], stem)

        return out
