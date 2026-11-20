from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict, fields
from typing import Any

# ticket statuses
PENDING, RUNNING, MERGED, PARKED, SPLIT, CANCELLED = (
    "pending", "running", "merged", "parked", "split", "cancelled")


class FC:
    """Failure classes (plan section 4)."""
    TEST_FAIL = "test_fail"
    SPEC_DISAGREE = "spec_disagree"
    FLAKY = "flaky"
    PERF_MISS = "perf_miss"
    NO_LOCK = "no_lock"
    REDLINE = "redline"
    LICENSE = "license"
    ENV = "env"
    BUDGET = "budget_or_loop"
    REGRESSION = "regression"
    ORACLE_TAMPER = "oracle_tamper"
    REVIEW = "review_change"


HARD_CLASSES = {FC.REDLINE, FC.LICENSE, FC.ORACLE_TAMPER}


@dataclass
class Budget:
    tokens: int = 400_000
    retries: int = 4
    wall_s: float = 1800.0
    used_tokens: int = 0
    used_usd: float = 0.0
    max_usd: float = 5.0
    t0: float = field(default_factory=time.monotonic)

    def charge(self, n: int, usd: float = 0.0) -> None:
        self.used_tokens += int(n)
        self.used_usd += float(usd)

    def exhausted(self) -> str | None:
        if self.used_tokens > self.tokens:
            return f"token budget exceeded ({self.used_tokens}>{self.tokens})"
        if self.used_usd > self.max_usd:
            return f"currency budget exceeded (${self.used_usd:.2f}>${self.max_usd:.2f})"
        if time.monotonic() - self.t0 > self.wall_s:
            return f"wall-time budget exceeded (>{self.wall_s:.0f}s)"
        return None

    def elapsed(self) -> float:
        return time.monotonic() - self.t0


@dataclass
class Ticket:
    id: str
    title: str
    release: str = ""
    cycle: str = ""
    area: str = "signals"
    modules: list[str] = field(default_factory=list)
    spec_refs: list[str] = field(default_factory=list)
    deps: list[str] = field(default_factory=list)
    description: str = ""
    exit_tags: list[str] = field(default_factory=list)
    requires_founder: list[str] = field(default_factory=list)   # queue kinds
    founder_ok: list[str] = field(default_factory=list)
    kind: str = "agent"          # agent | human | child
    parent: str | None = None
    perf_gate: bool = False
    estimate_h: float = 1.0
    status: str = PENDING
    attempts: int = 0
    paths: list[str] = field(default_factory=list)   # child tickets: files in scope
    depth: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Ticket":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


@dataclass
class WorkPacket:
    """The only thing agents hand to each other."""
    ticket: Ticket
    budget: Budget
    requirements: list[dict] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)     # oracle test files
    interface: dict = field(default_factory=dict)
    tasks: list[dict] = field(default_factory=list)
    artefacts: dict = field(default_factory=dict)           # in-memory only
    history: list[dict] = field(default_factory=list)       # failures so far
    parent_chain: list[str] = field(default_factory=list)

    def checker_view(self) -> dict:
        """What the independent Checker may see: no builder reasoning."""
        return {"ticket": self.ticket.id, "requirements": self.requirements,
                "acceptance": self.acceptance}


@dataclass
class Failure:
    cls: str
    stage: str
    summary: str
    details: dict = field(default_factory=dict)
    log: str = ""


@dataclass
class Verdict:
    passed: bool
    cls: str = ""
    summary: str = ""
    failing: list[dict] = field(default_factory=list)
    flaky: list[str] = field(default_factory=list)
    log: str = ""
    stats: dict[str, Any] = field(default_factory=dict)


@dataclass
class TicketResult:
    status: str
    attempts: int = 0
    tokens: int = 0
    wall_s: float = 0.0
    note: str = ""


class AgentError(Exception):
    pass


class Stop(Exception):
    """Controlled terminal outcome for a ticket (parked, split, ...)."""
    def __init__(self, result: TicketResult):
        super().__init__(result.note)
        self.result = result
