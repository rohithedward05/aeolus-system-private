"""AEOLUS Doctor: Preflight diagnostic checks.
Checks:
- Python version (>= 3.11, tested range 3.11-3.13)
- API keys presence (NEVER prints key values)
- 1-token model ping for active backend
- Git working tree cleanliness
- Specification file sizes (>= 20 KB, no stubs)
- External tools (pytest, ruff, docker/podman, pocket_trk, gnss-sdr)
Non-zero exit with actionable fix hints if critical checks fail.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .config import Config
from .specs import MIN_SPEC_BYTES, is_valid_spec_file


def run_doctor(project_dir: str | Path = ".") -> int:
    """Runs all doctor diagnostic checks and returns exit code (0 = ok, 1 = failure)."""
    root = Path(project_dir).resolve()
    cfg = Config(project=root)

    print("=" * 60)
    print(" AEOLUS PREFLIGHT DOCTOR")
    print("=" * 60)

    failures: list[str] = []
    warnings: list[str] = []

    # 1. Python Version
    py_ver = sys.version_info
    py_str = f"{py_ver.major}.{py_ver.minor}.{py_ver.micro}"
    if py_ver < (3, 11):
        print(f" [FAIL] Python Version: {py_str} (requires >= 3.11)")
        failures.append("Upgrade Python to 3.11 or higher.")
    elif py_ver >= (3, 14):
        warn_msg = f"Python {py_ver.major}.{py_ver.minor} is outside the tested range 3.11-3.13. Install Python 3.12 from python.org and re-run."
        print(f" [WARN] {warn_msg}")
        warnings.append(warn_msg)
    else:
        print(f" [PASS] Python Version: {py_str}")

    # 2. API Keys & Model Configuration (NEVER print key values)
    keys = {
        "Gemini": os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"),
        "Anthropic": os.environ.get("ANTHROPIC_API_KEY"),
        "OpenAI": os.environ.get("OPENAI_API_KEY"),
    }

    active_backend = cfg.backend
    print(f" [INFO] Active LLM Backend: {active_backend}")

    # Validate model name for live API backends
    model_valid = True
    if active_backend in ("gemini", "anthropic", "openai"):
        if not cfg.model or not str(cfg.model).strip():
            print(f" [FAIL] Model Name: [UNSET] (Required for active backend '{active_backend}')")
            failures.append(f"Model name is unset for backend '{active_backend}'. Set AEOLUS_MODEL environment variable or pass --model.")
            model_valid = False
        else:
            print(f" [PASS] Model Name: {cfg.model} (Hard: {getattr(cfg, 'model_hard', cfg.model)})")
            print(f" [WARN] Model Name '{cfg.model}': UNVERIFIED against live provider documentation. Confirm exact model identifier before production use.")
            warnings.append(f"Model '{cfg.model}' has not been verified against live {active_backend} provider documentation.")

    for name, val in keys.items():
        if val:
            print(f" [PASS] {name} API Key: [PRESENT] ({len(val)} chars, redacted)")
        else:
            status_str = "[MISSING]"
            if active_backend.lower() == name.lower():
                print(f" [FAIL] {name} API Key: {status_str} (Required for active backend '{active_backend}')")
                failures.append(f"Set {name.upper()}_API_KEY in your environment or .env file.")
            else:
                print(f" [INFO] {name} API Key: {status_str}")

    # 3. 1-Token Model Ping
    is_busy = False
    if active_backend in ("gemini", "anthropic", "openai"):
        active_key = next((v for k, v in keys.items() if k.lower() == active_backend.lower()), None)
        if not model_valid:
            warnings.append(f"Skipped model ping because model name is unset for backend '{active_backend}'.")
        elif active_key:
            try:
                from .llm import create_llm, LLMBusyError, LLMAuthError, LLMModelError, LLMNetworkError
                llm = create_llm(cfg)
                t0 = time.monotonic()
                res = llm.complete("doctor", "Reply with OK", "ping")
                dur_ms = (time.monotonic() - t0) * 1000
                print(f" [PASS] 1-Token Model Ping: OK ({dur_ms:.0f} ms, tokens: {res.tokens})")
            except LLMBusyError as e:
                print(f" [WARN] 1-Token Model Ping: {e}")
                warnings.append(str(e))
                is_busy = True
            except LLMModelError as e:
                print(f" [FAIL] 1-Token Model Ping: {e}")
                failures.append("model name rejected by provider: set AEOLUS_MODEL")
            except LLMAuthError as e:
                print(f" [FAIL] 1-Token Model Ping: {e}")
                failures.append("API key rejected: check the key")
            except LLMNetworkError as e:
                print(f" [FAIL] 1-Token Model Ping: {e}")
                failures.append("network problem")
            except Exception as e:
                err_str = str(e)
                if any(b in err_str for b in ("429", "503", "529", "busy or rate-limited")):
                    msg = "provider busy or rate-limited, NOT a config error. Wait and retry. Retries used: 4"
                    print(f" [WARN] 1-Token Model Ping: {msg}")
                    warnings.append(msg)
                    is_busy = True
                elif "404" in err_str or "model name rejected" in err_str:
                    msg = "model name rejected by provider: set AEOLUS_MODEL"
                    print(f" [FAIL] 1-Token Model Ping: {msg}")
                    failures.append(msg)
                elif any(k in err_str for k in ("401", "403", "API key rejected", "key rejected")):
                    msg = "API key rejected: check the key"
                    print(f" [FAIL] 1-Token Model Ping: {msg}")
                    failures.append(msg)
                elif "network" in err_str.lower() or "timeout" in err_str.lower():
                    msg = "network problem"
                    print(f" [FAIL] 1-Token Model Ping: {msg}")
                    failures.append(msg)
                else:
                    print(f" [FAIL] 1-Token Model Ping: Error ({e})")
                    failures.append(f"Check network connectivity or API key validity for backend '{active_backend}'.")
        else:
            warnings.append(f"Skipped model ping because {active_backend.upper()}_API_KEY is not set.")
    else:
        print(" [PASS] Offline/Scripted Backend: Ready")

    # 4. Git Cleanliness
    git_bin = shutil.which("git")
    if git_bin and (root / ".git").exists():
        try:
            res = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, check=True)
            if not res.stdout.strip():
                print(" [PASS] Git Working Tree: Clean")
            else:
                dirty_count = len(res.stdout.strip().splitlines())
                print(f" [WARN] Git Working Tree: Dirty ({dirty_count} changed/untracked files)")
                warnings.append("Working tree is dirty. Git mode (--git) requires a clean tree.")
        except Exception as e:
            print(f" [WARN] Git Check Failed: {e}")
    else:
        print(" [INFO] Git Repository: Not detected in project root")

    # 5. Specification Document Sizes
    specs_dir = root / "specs"
    if specs_dir.is_dir():
        spec_files = [f for f in sorted(specs_dir.glob("*.txt")) if not f.name.endswith(".meta.json")]
        if not spec_files:
            spec_files = [f for f in sorted(specs_dir.glob("*")) if f.is_file() and not f.name.endswith(".meta.json")]

        if spec_files:
            all_valid = True
            for sf in spec_files:
                size_kb = sf.stat().st_size / 1024.0
                if is_valid_spec_file(sf, allow_demo_excerpt=False):
                    print(f" [PASS] Spec '{sf.name}': {size_kb:.1f} KB (>= 20 KB requirement)")
                else:
                    print(f" [FAIL] Spec '{sf.name}': {size_kb:.1f} KB (Stub under 20 KB rejected!)")
                    all_valid = False
            if not all_valid:
                failures.append("One or more specifications are stubs (< 20 KB). Ingest real ICDs via 'aeolus specs add'.")
        else:
            print(" [WARN] Specs: No specification documents found in specs/")
            warnings.append("specs/ directory is empty. Add specifications using 'aeolus specs add <file> --name <NAME>'.")
    else:
        print(" [WARN] Specs: specs/ directory does not exist")
        warnings.append("Create specs/ directory and add specifications via 'aeolus specs add'.")

    # 6. External Tools
    tools = [
        ("pytest", "pip install pytest", False),
        ("ruff", "pip install ruff", False),
        ("docker", "Install Docker Desktop or Podman for container isolation", False),
        ("podman", "Install Podman", False),
        ("pocket_trk", "Install pocket_trk for GNSS carrier tracking analysis", False),
        ("gnss-sdr", "Install gnss-sdr for software-defined GNSS receiver decoding", False),
    ]

    for tool_name, hint, is_critical in tools:
        found = shutil.which(tool_name) is not None
        if found:
            print(f" [PASS] Tool '{tool_name}': Found ({shutil.which(tool_name)})")
        else:
            if is_critical:
                print(f" [FAIL] Tool '{tool_name}': Missing")
                failures.append(f"Install '{tool_name}': {hint}")
            else:
                print(f" [INFO] Tool '{tool_name}': Not found (optional: {hint})")

    print("-" * 60)
    if failures:
        print("\n [!] PREFLIGHT CHECKS FAILED:")
        for idx, f in enumerate(failures, 1):
            print(f"   {idx}. {f}")
        print("\nPlease fix the above issues before running the build pipeline.")
        return 1
    elif is_busy:
        print("\n [WARN] Preflight encountered provider-busy condition:")
        for idx, w in enumerate(warnings, 1):
            print(f"   {idx}. {w}")
        return 2
    elif warnings:
        print("\n [OK] Preflight passed with warnings:")
        for idx, w in enumerate(warnings, 1):
            print(f"   {idx}. {w}")
        return 0
    else:
        print("\n [OK] All preflight checks passed perfectly.")
        return 0
