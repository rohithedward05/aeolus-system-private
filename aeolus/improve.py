"""Self-improvement machinery: lessons ledger, replay benchmark, calibration."""
from __future__ import annotations

import json
import statistics
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path


class Lessons:
    def __init__(self, path):
        self.path = Path(path)

    def add(self, **rec):
        rec["ts"] = round(time.time(), 3)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def all(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def counts(self) -> Counter:
        return Counter(l.get("tag") for l in self.all() if l.get("tag"))


@dataclass
class CaseResult:
    case: str
    passed: bool
    attempts: int


@dataclass
class BenchResult:
    results: list[CaseResult]

    @property
    def pass_rate(self) -> float:
        return sum(r.passed for r in self.results) / len(self.results) if self.results else 0.0

    @property
    def mean_attempts(self) -> float:
        return statistics.mean(r.attempts for r in self.results) if self.results else 0.0

    def passed_set(self) -> set[str]:
        return {r.case for r in self.results if r.passed}


def promotion_gate(base: BenchResult, cand: BenchResult) -> tuple[bool, str]:
    """Promote only if: no regression, and either more cases pass or fewer attempts are needed."""
    regress = base.passed_set() - cand.passed_set()
    if regress:
        return False, f"regressed cases: {sorted(regress)}"
    if cand.pass_rate > base.pass_rate:
        return True, f"pass rate {base.pass_rate:.2f} -> {cand.pass_rate:.2f}"
    if cand.pass_rate == base.pass_rate and cand.mean_attempts < base.mean_attempts:
        return True, f"mean attempts {base.mean_attempts:.2f} -> {cand.mean_attempts:.2f}"
    return False, "no measurable improvement"


class ReplayBench:
    """Past tickets (including failed ones) stored as replayable cases."""

    def __init__(self, root, max_cases=50):
        self.root, self.max_cases = Path(root), max_cases
        self.root.mkdir(parents=True, exist_ok=True)

    def add(self, case_id: str, case: dict):
        (self.root / f"{case_id}.json").write_text(json.dumps(case), encoding="utf-8")
        files = sorted(self.root.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for old in files[:-self.max_cases]:
            old.unlink()

    def cases(self, limit: int = 12, prefer: str | None = None) -> list[dict]:
        cs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.root.glob("*.json"),
                                                         key=lambda p: p.stat().st_mtime, reverse=True)]
        if prefer:
            cs.sort(key=lambda c: c["ticket"]["id"] != prefer)
        return cs[:limit]


class Calibration:
    def __init__(self, path):
        self.path = Path(path)

    def record(self, ticket: str, estimate_h: float, actual_s: float, attempts: int, tokens: int):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ticket": ticket, "estimate_h": estimate_h,
                                "actual_h": actual_s / 3600, "attempts": attempts, "tokens": tokens}) + "\n")

    def rows(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def factor(self) -> float | None:
        r = [x["actual_h"] / x["estimate_h"] for x in self.rows() if x["estimate_h"] > 0]
        return statistics.median(r) if r else None
