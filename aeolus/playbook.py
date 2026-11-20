"""Versioned, learnable agent instructions. The charter is code (immutable);
learned rules live in state and can be added only through the replay gate."""
from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

IMMUTABLE_ROLES = {"checker", "guardian", "watchdog", "retro", "release"}
TUNABLE_ROLES = {"marshal", "spec_analyst", "architect", "builder", "reviewer", "performance", "debugger"}


class PlaybookError(Exception):
    pass


class Playbooks:
    def __init__(self, root: Path | None, charters: dict[str, str], persist: bool = True):
        self.root = Path(root) if root else None
        self.charters, self.persist = charters, persist and root is not None
        self._lock = threading.Lock()
        self.data: dict[str, dict] = {}
        if self.persist:
            self.root.mkdir(parents=True, exist_ok=True)
            for f in self.root.glob("*.json"):
                self.data[f.stem] = json.loads(f.read_text(encoding="utf-8"))

    def _role(self, role):
        return self.data.setdefault(role, {"version": 0, "rules": [], "history": []})

    def version(self, role: str) -> int:
        return self._role(role)["version"]

    def rules(self, role: str) -> list[dict]:
        return list(self._role(role)["rules"])

    def text(self, role: str) -> str:
        rules = self.rules(role)
        out = self.charters.get(role, "")
        if rules:
            out += "\n\nLEARNED RULES (from past tickets; follow them):\n" + "\n".join(
                f"- [{r['tag']}] {r['text']}" for r in rules)
        return out

    def add_rule(self, role: str, tag: str, text: str, evidence: dict) -> int:
        if role in IMMUTABLE_ROLES:
            raise PlaybookError(f"role '{role}' is part of the constitution and cannot be modified")
        if role not in TUNABLE_ROLES:
            raise PlaybookError(f"unknown role '{role}'")
        with self._lock:
            d = self._role(role)
            if any(r["tag"] == tag for r in d["rules"]):
                return d["version"]
            d["version"] += 1
            d["rules"].append({"tag": tag, "text": text, "evidence": evidence, "added_v": d["version"]})
            d["history"].append({"v": d["version"], "action": "add", "tag": tag})
            self._save(role)
            return d["version"]

    def rollback(self, role: str, to_version: int) -> None:
        with self._lock:
            d = self._role(role)
            d["rules"] = [r for r in d["rules"] if r["added_v"] <= to_version]
            d["version"] += 1
            d["history"].append({"v": d["version"], "action": f"rollback_to_{to_version}"})
            self._save(role)

    def overlay(self, role: str, tag: str, text: str) -> "Playbooks":
        """In-memory candidate view used by replay evaluation; never persisted."""
        c = Playbooks(None, self.charters, persist=False)
        c.data = copy.deepcopy(self.data)
        d = c._role(role)
        d["rules"].append({"tag": tag, "text": text, "evidence": {}, "added_v": d["version"] + 1})
        return c

    def _save(self, role):
        if self.persist:
            (self.root / f"{role}.json").write_text(json.dumps(self.data[role], indent=1), encoding="utf-8")
