"""Cost and token accounting per ticket, role, and provider.
Enforces hard per-run and per-day caps, emergency kill switch,
and persistent currency tracking for CLI and UI.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# UNVERIFIED ESTIMATED PRICING TABLE (USD per 1,000,000 tokens blended input/output)
# WARNING: All pricing rates below are UNVERIFIED estimates based on memory, NOT sourced from live billing documentation.
# No live provider billing documentation or source dates are available for these rates.
# They MUST be checked against live provider billing pages before budgeting or setting production spend caps.
PRICING_PER_1M: dict[str, float] = {
    # Gemini (UNVERIFIED: unsourced estimate)
    "gemini-2.5-flash": 0.30,
    "gemini-2.5-pro": 2.50,
    "gemini-3-flash-preview": 0.30,
    "gemini-1.5-flash": 0.30,
    "gemini-1.5-pro": 2.50,
    # Anthropic (UNVERIFIED: unsourced estimate)
    "claude-3-5-sonnet-20241022": 6.00,
    "claude-sonnet-5-5": 6.00,
    "claude-3-haiku-20240307": 0.80,
    # OpenAI (UNVERIFIED: unsourced estimate)
    "gpt-4o": 5.00,
    "gpt-4o-mini": 0.30,
    # Offline/Scripted (Deterministic: zero cost)
    "scripted": 0.00,
    "mock": 0.00,
}


def compute_cost(tokens: int, provider: str, model: str) -> float | None:
    """Computes USD cost based on token count, provider, and model name.

    Models ending in ':free' are $0.
    Unknown models return None (cost unknown), not an invented number.
    """
    model_str = (model or "").strip().lower()
    if model_str.endswith(":free"):
        return 0.0
    if provider.lower() in ("scripted", "mock") or model_str in ("scripted", "mock"):
        return 0.0
    rate = PRICING_PER_1M.get(model_str)
    if rate is not None:
        return (tokens / 1_000_000.0) * rate
    return None


class BudgetExceededError(Exception):
    """Raised when hard per-run or per-day currency limits are exceeded."""
    pass


class KillSwitchTriggeredError(Exception):
    """Raised when the emergency kill switch is activated."""
    pass


@dataclass
class CostTracker:
    state_dir: Path
    max_run_usd: float = 25.0
    max_day_usd: float = 100.0
    records_file: Path = field(init=False)
    run_start_time: float = field(default_factory=time.time)
    run_tokens: int = 0
    run_usd: float = 0.0
    has_unknown_cost: bool = False

    def __post_init__(self):
        self.state_dir = Path(self.state_dir)
        self.records_file = self.state_dir / "cost_ledger.jsonl"
        self._load_run_totals()

    def _load_run_totals(self):
        if not self.records_file.exists():
            return
        try:
            with open(self.records_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    rec = json.loads(line)
                    if rec.get("ts", 0) >= self.run_start_time:
                        self.run_tokens += int(rec.get("tokens", 0))
                        u = rec.get("usd")
                        if u is not None:
                            self.run_usd += float(u)
                        else:
                            self.has_unknown_cost = True
        except (OSError, json.JSONDecodeError):
            pass

    def is_kill_switch_active(self) -> bool:
        """Returns True if KILL_SWITCH file or env var is present."""
        if os.environ.get("AEOLUS_KILL_SWITCH", "").lower() in ("1", "true", "yes"):
            return True
        kill_file = self.state_dir / "KILL_SWITCH"
        return kill_file.exists()

    def activate_kill_switch(self, reason: str = "Manual stop") -> None:
        """Activates emergency kill switch."""
        kill_file = self.state_dir / "KILL_SWITCH"
        try:
            kill_file.write_text(f"Kill switch activated at {time.time()}: {reason}\n", encoding="utf-8")
        except OSError:
            pass

    def deactivate_kill_switch(self) -> None:
        """Removes kill switch flag."""
        kill_file = self.state_dir / "KILL_SWITCH"
        if kill_file.exists():
            try:
                kill_file.unlink()
            except OSError:
                pass

    def record_usage(self, ticket: str, role: str, provider: str, model: str, tokens: int) -> float | None:
        """Records token usage, computes USD cost, checks limits, and persists record."""
        if self.is_kill_switch_active():
            raise KillSwitchTriggeredError("AEOLUS Kill Switch is ACTIVE: All model calls halted immediately.")

        usd = compute_cost(tokens, provider, model)
        self.run_tokens += tokens
        if usd is not None:
            self.run_usd += usd
        else:
            self.has_unknown_cost = True

        record = {
            "ts": time.time(),
            "ticket": ticket,
            "role": role,
            "provider": provider,
            "model": model,
            "tokens": tokens,
            "usd": round(usd, 6) if usd is not None else None,
        }

        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with open(self.records_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except OSError:
            pass

        # Check hard limits
        if self.run_usd > self.max_run_usd:
            self.activate_kill_switch(f"Hard per-run limit exceeded (${self.run_usd:.2f} > ${self.max_run_usd:.2f})")
            raise BudgetExceededError(
                f"Hard per-run budget exceeded: ${self.run_usd:.2f} > ${self.max_run_usd:.2f}. "
                "Kill switch automatically activated to prevent runaway spend."
            )

        daily_usd = self.get_daily_usd()
        if daily_usd > self.max_day_usd:
            self.activate_kill_switch(f"Hard per-day limit exceeded (${daily_usd:.2f} > ${self.max_day_usd:.2f})")
            raise BudgetExceededError(
                f"Hard per-day budget exceeded: ${daily_usd:.2f} > ${self.max_day_usd:.2f}. "
                "Kill switch automatically activated."
            )

        return usd

    def get_daily_usd(self) -> float:
        """Computes total USD spend within the current 24-hour UTC day."""
        now = time.time()
        day_start = now - (now % 86400)
        total = 0.0
        if not self.records_file.exists():
            return total
        try:
            with open(self.records_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    rec = json.loads(line)
                    if rec.get("ts", 0) >= day_start:
                        u = rec.get("usd")
                        if u is not None:
                            total += float(u)
        except (OSError, json.JSONDecodeError):
            pass
        return total

    def summary(self) -> dict[str, Any]:
        """Returns comprehensive breakdown of tokens and currency accounting."""
        by_ticket: dict[str, dict[str, Any]] = {}
        by_role: dict[str, dict[str, Any]] = {}
        by_provider: dict[str, dict[str, Any]] = {}
        total_tokens = 0
        total_usd = 0.0
        has_lifetime_unknown = False

        if self.records_file.exists():
            try:
                with open(self.records_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        r = json.loads(line)
                        t = r.get("ticket") or "general"
                        role = r.get("role") or "unknown"
                        prov = r.get("provider") or "unknown"
                        tok = int(r.get("tokens", 0))
                        u = r.get("usd")

                        total_tokens += tok
                        if u is not None:
                            total_usd += float(u)
                        else:
                            has_lifetime_unknown = True

                        if t not in by_ticket:
                            by_ticket[t] = {"tokens": 0, "usd": 0.0}
                        by_ticket[t]["tokens"] += tok
                        if u is not None:
                            by_ticket[t]["usd"] += float(u)
                        else:
                            by_ticket[t]["cost_unknown"] = True

                        if role not in by_role:
                            by_role[role] = {"tokens": 0, "usd": 0.0}
                        by_role[role]["tokens"] += tok
                        if u is not None:
                            by_role[role]["usd"] += float(u)
                        else:
                            by_role[role]["cost_unknown"] = True

                        if prov not in by_provider:
                            by_provider[prov] = {"tokens": 0, "usd": 0.0}
                        by_provider[prov]["tokens"] += tok
                        if u is not None:
                            by_provider[prov]["usd"] += float(u)
                        else:
                            by_provider[prov]["cost_unknown"] = True
            except (OSError, json.JSONDecodeError):
                pass

        return {
            "run_tokens": self.run_tokens,
            "run_usd": round(self.run_usd, 4) if not self.has_unknown_cost else None,
            "cost_unknown": self.has_unknown_cost,
            "daily_usd": round(self.get_daily_usd(), 4),
            "lifetime_tokens": total_tokens,
            "lifetime_usd": round(total_usd, 4) if not has_lifetime_unknown else None,
            "max_run_usd": self.max_run_usd,
            "max_day_usd": self.max_day_usd,
            "kill_switch_active": self.is_kill_switch_active(),
            "by_ticket": by_ticket,
            "by_role": by_role,
            "by_provider": by_provider,
        }
