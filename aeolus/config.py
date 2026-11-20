from __future__ import annotations
import os
from dataclasses import dataclass, field
from pathlib import Path


def load_env_file(path: Path) -> None:
    """Loads key=value pairs from a .env file into os.environ without overwriting existing keys."""
    if os.environ.get("AEOLUS_TEST_HERMETIC") == "1":
        repo_root = Path(__file__).parent.parent.resolve()
        if path.resolve() == (repo_root / ".env").resolve():
            return
    if not path.is_file():
        return
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except OSError:
        pass


@dataclass
class Config:
    project: Path
    state: Path | None = None
    backend: str = "scripted"            # scripted | anthropic | gemini | openai
    model: str = ""
    model_hard: str = ""
    max_parallel: int = 3
    ticket_tokens: int = 400_000
    ticket_wall_s: float = 1800.0
    max_failures: int = 4
    flaky_reruns: int = 5
    step_timeout_s: int = 300
    perf_threshold: float = 1.5
    enforce_perf: bool = True
    spot_check_first: int = 3
    rederive_fraction: float = 0.34
    rule_min_occurrences: int = 1
    bench_replay_max: int = 12
    bench_max: int = 50
    stall_s: float = 600.0
    watch_poll_s: float = 30.0
    test_runner: str = "auto"            # auto | pytest | mini
    static_tools: tuple = ("ruff",)
    max_split_depth: int = 2
    sandbox: str = "subprocess"          # subprocess | docker | podman
    git_mode: bool = False
    max_run_usd: float = 25.0
    max_day_usd: float = 100.0
    verbose: bool = False
    role_models: dict = field(default_factory=dict)   # {"builder": "gemini:gemini-2.5-flash", "checker": ...}

    def __post_init__(self):
        import os
        self.project = Path(self.project).resolve()
        self.state = Path(self.state) if self.state else self.project / ".aeolus"
        try:
            self.state.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        # Auto-load environment variables from .env files if present (never override, never log values)
        for env_path in (self.project / ".env", self.state / ".env", Path(__file__).parent.parent / ".env"):
            load_env_file(env_path)

        # Auto-detect backend from available API keys if defaulted
        if self.backend in ("scripted", "auto"):
            if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
                self.backend = "gemini"
            elif os.environ.get("ANTHROPIC_API_KEY"):
                self.backend = "anthropic"
            elif os.environ.get("OPENAI_API_KEY"):
                self.backend = "openai"

        # Honor environment variable overrides for model IDs
        if "AEOLUS_MODEL" in os.environ and os.environ["AEOLUS_MODEL"].strip():
            self.model = os.environ["AEOLUS_MODEL"].strip()
        if "AEOLUS_MODEL_HARD" in os.environ and os.environ["AEOLUS_MODEL_HARD"].strip():
            self.model_hard = os.environ["AEOLUS_MODEL_HARD"].strip()

        # Anthropic: claude-sonnet-5-5 may remain the default (confirmed by founder)
        if self.backend == "anthropic":
            if not self.model:
                self.model = "claude-sonnet-5-5"
            if not self.model_hard:
                self.model_hard = self.model
