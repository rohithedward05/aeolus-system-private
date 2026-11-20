"""The parked queue: everything that needs the founder, without blocking other work."""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path

KINDS = {"decided_change", "redline", "release_signing", "legal", "spend", "spec_gap",
         "spec_missing", "arch_gap", "oracle_spot_check", "oracle_disagreement", "stuck",
         "license", "exit_test_env", "human_task", "table_unverified", "symbols_unverified"}


@dataclass
class Parked:
    id: str
    kind: str
    ticket: str | None
    title: str
    detail: str
    recommendation: str
    default: str
    blocks: list[str] = field(default_factory=list)
    status: str = "open"            # open | approved | rejected
    created: float = field(default_factory=time.time)
    resolved: float | None = None
    note: str = ""
    applied: bool = False


class ParkedQueue:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.items: list[Parked] = []
        if self.path.exists():
            self.items = [Parked(**d) for d in json.loads(self.path.read_text(encoding="utf-8"))]

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([asdict(i) for i in self.items], indent=1), encoding="utf-8")

    def add(self, kind, ticket, title, detail, recommendation, default, blocks=None) -> Parked:
        assert kind in KINDS, kind
        with self._lock:
            for i in self.items:
                if i.status == "open" and i.kind == kind and i.ticket == ticket and i.title == title:
                    return i
            p = Parked(uuid.uuid4().hex[:6], kind, ticket, title, detail, recommendation,
                       default, list(blocks if blocks is not None else ([ticket] if ticket else [])))
            self.items.append(p)
            self._save()
            return p

    def open(self) -> list[Parked]:
        return [i for i in self.items if i.status == "open"]

    def get(self, pid: str) -> Parked:
        for i in self.items:
            if i.id == pid:
                return i
        raise KeyError(pid)

    def resolve(self, pid: str, approve: bool, note: str = "") -> Parked:
        with self._lock:
            p = self.get(pid)
            p.status, p.resolved, p.note = ("approved" if approve else "rejected"), time.time(), note
            self._save()
            return p

    def digest(self, header: str = "", limit: int = 15) -> str:
        lines = [header] if header else []
        op = self.open()
        if not op:
            lines.append("Nothing needs you.")
        for i in op[:limit]:
            lines.append(f"[{i.id}] {i.kind.upper()} - {i.title}")
            lines.append(f"     {i.detail}")
            lines.append(f"     Recommend: {i.recommendation}  |  If ignored: {i.default}")
        if len(op) > limit:
            lines.append(f"... and {len(op) - limit} more (aeolus digest --all)")
        if op:
            lines.append("Reply with: aeolus approve <id> | aeolus reject <id>")
        return "\n".join(lines)
