# AEOLUS - Autonomous Multi-Agent Build System for PhantomLayer Research

Takes the release plan (R0-R5, cycles A1-A8 / C-cycles) and drives it to completion: spec -> requirements and oracle -> architecture -> build -> independent check -> review -> performance gate -> merge -> release candidate, with retries, rerouting, auto-revert, and a self-improvement loop.

You only see a short **digest** of things that genuinely need you; everything else continues without you.

Pure stdlib Python 3.11-3.13. Optional: `cryptography` (signing), `pytest` (test runner), `ruff` (static check).

---

## Supported Python Versions & Windows Installation

AEOLUS strictly targets Python 3.11 through 3.13:
- An independent reviewer ran 119 tests on Python 3.12.3 (Linux).
- The founder ran tests on Python 3.11.9 (Windows).
- Only Python 3.11-3.13 counts; results on unreleased or experimental versions such as Python 3.15 are unsupported and do not count.

### Install the Right Python (Windows)
1. Download the Python 3.11 or Python 3.12 installer from python.org.
2. During setup, tick the checkbox that says "Add python.exe to PATH" before clicking Install.
3. Open a NEW PowerShell window after installation finishes so that your terminal picks up the updated PATH.
4. Verify your installation by running `py -3.11 --version` or `py -3.12 --version`.
5. Run the project CLI by executing `py -3.11 -m aeolus.cli demo` (or `py -3.11 -m aeolus.cli doctor`).
6. Run the automated test suite by executing `py -3.11 -m unittest discover -s tests`.

---

## 1. Quick Start

### A. Run the Demo (offline, no API key required)
```powershell
python -m aeolus.cli demo
# Or simply using the launcher:
aeolus demo
```
This runs the full multi-agent pipeline on a sample ticket set, simulating:
- Ticket execution and code generation.
- Failure diagnosis by the Debugger with mandatory regression tests.
- Self-improvement: learned rule promotion via replay evaluation (`1.50 -> 1.00` attempts).
- Red-line hard block for charter violations (e.g. telemetry/cloud attempts).
- Release candidate cutting with complete evidence chain and hash-chained ledger.

### B. Run the Test Suite
```powershell
py -3.11 -m unittest discover -s tests -p "test_*.py"
```
The test suite runs hermetically with zero external network dependencies. An independent reviewer executed 119 tests on Python 3.12.3 (Linux), and the founder tested on Python 3.11.9 (Windows). Only Python 3.11-3.13 counts; results from unverified or experimental versions such as Python 3.15 do not count.

---

## 2. Verified vs Unverified Status

In strict adherence to AEOLUS engineering guidelines, here is the honest verification status:

### A. Verified by Tests (Mapped to Exact Test Cases)
Every bullet below is exercised by an automated test in `tests/`:

1. **Secret Defense & File Exclusion:**
   - Secret globs (`.env*`, `*.pem`, `*.key`, `id_*`, `credentials*`, `secrets*`) excluded from snapshots: `tests/test_security.py::SecretExclusionTests::test_secret_patterns_excluded_from_snapshot`
   - Secret globs excluded from build sandbox: `tests/test_security.py::SecretExclusionTests::test_secret_patterns_excluded_from_sandbox`
   - Red-Line Guardian blocks patches touching secret files: `tests/test_security.py::GuardianSecurityTests::test_guardian_rejects_patch_touching_secret_files`
   - Red-Line Guardian blocks patches referencing API key variables: `tests/test_security.py::GuardianSecurityTests::test_guardian_rejects_patch_referencing_api_keys`
   - `.env` loader preserves existing env vars without overriding: `tests/test_security.py::EnvLoaderTests::test_env_loader_does_not_override_existing_vars`
   - `.env` loader redacts secret values from logs: `tests/test_security.py::EnvLoaderTests::test_env_loader_does_not_log_values`

2. **UI Protocol Security & Backend Gates:**
   - Missing session token rejected with HTTP 403: `tests/test_ui.py::UIServerSecurityTests::test_missing_token_rejected_with_403`
   - Invalid session token rejected with HTTP 403: `tests/test_ui.py::UIServerSecurityTests::test_invalid_token_rejected_with_403`
   - Unauthorized Host header rejected with HTTP 403: `tests/test_ui.py::UIServerSecurityTests::test_bad_host_rejected_with_403`
   - Unauthorized Origin header rejected with HTTP 403: `tests/test_ui.py::UIServerSecurityTests::test_bad_origin_rejected_with_403`
   - Cross-origin non-JSON POST rejected: `tests/test_ui.py::UIServerSecurityTests::test_cross_origin_text_plain_post_rejected`
   - Oversized body payloads rejected: `tests/test_ui.py::UIServerSecurityTests::test_oversized_payload_rejected`
   - Stack traces suppressed from all error responses: `tests/test_ui.py::UIServerSecurityTests::test_error_responses_never_leak_stack_traces`
   - Missing API keys blocked with HTTP 400 on non-demo runs: `tests/test_ui.py::UIServerIntegrationTests::test_api_run_rejects_missing_keys_on_non_demo_project`
   - Demo project permitted to run without API keys: `tests/test_ui.py::UIServerIntegrationTests::test_api_run_allows_demo_project_without_keys`
   - Concurrent/double-start runs rejected with HTTP 409 Conflict: `tests/test_ui.py::UIServerIntegrationTests::test_double_start_returns_409`
   - SSE progress event streaming: `tests/test_ui.py::UIServerIntegrationTests::test_sse_events_stream`

3. **Specification Ingestion & Citation Ground Truth:**
   - Real ICD conversion via `pdftotext -layout` with form feeds: `tests/test_integrity.py::SpecsIngestionTests::test_real_pdf_ingestion_with_pdftotext`
   - Conversion corrupted with NUL bytes rejected: `tests/test_integrity.py::SpecsIngestionTests::test_nul_bytes_rejected`
   - Section anchor indexing (`.index.json`): `tests/test_integrity.py::SpecsIngestionTests::test_section_index_built_with_pages_and_keywords`
   - Section-aware retrieval in `specs_for()`: `tests/test_integrity.py::SpecsIngestionTests::test_specs_for_retrieves_relevant_sections`
   - Requirement citation validation against index with re-ask loop: `tests/test_integrity.py::SpecsIngestionTests::test_spec_analyst_citation_validation`
   - Ground truth citations verified against ingested files: `tests/test_integrity.py::SpecsIngestionTests::test_spec_citations_in_docs_match_actual_spec_pages`
   - Verification that obsolete hallucinated citations fail: `tests/test_integrity.py::SpecsIngestionTests::test_old_hallucinated_citations_fail`

4. **Pipeline Retry & Corrective Feedback:**
   - Stage retries in `_run_stage_with_retry` pass previous error messages to prompts: `tests/test_pipeline.py::PipelineRetryTests::test_stage_retries_with_error_feedback`

5. **Git Worktree Isolation & Merge:**
   - Dirty working tree rejected in `--git` mode: `tests/test_engine_live.py::GitIntegrationTests::test_dirty_tree_rejected`
   - Per-ticket worktree creation and deterministic `--no-ff` merge to `aeolus/dev`: `tests/test_engine_live.py::GitIntegrationTests::test_git_mode_success_path_merges_to_aeolus_dev`
   - Worktree and branch cleanup on failure: `tests/test_engine_live.py::GitIntegrationTests::test_git_mode_failure_cleans_worktree_and_branch`

6. **Cost Accounting & Diff Patching:**
   - Hard currency caps enforced: `tests/test_engine_live.py::CostTrackerTests::test_cost_tracker_enforces_run_cap`
   - Emergency kill switch halts model calls: `tests/test_engine_live.py::CostTrackerTests::test_kill_switch_blocks_calls`
   - Diff-based search/replace patching: `tests/test_engine_live.py::DiffsTests::test_search_replace_patching`

7. **Doctor Diagnostics & Model Configuration:**
   - Doctor diagnostic passes on valid setup: `tests/test_engine_live.py::DoctorPreflightTests::test_doctor_runs_and_passes_on_valid_setup`
   - Doctor fails when model name is unset for active API backend: `tests/test_engine_live.py::DoctorPreflightTests::test_doctor_fails_when_model_unset_for_api_backend`
   - Doctor emits warning for unverified model name: `tests/test_engine_live.py::DoctorPreflightTests::test_doctor_warns_on_unverified_model`
   - Pricing tables and backend docs labeled UNVERIFIED: `tests/test_engine_live.py::DoctorPreflightTests::test_pricing_and_backends_doc_labeled_unverified`
   - Loud warning emitted on unverified model fallbacks: `tests/test_engine_live.py::PerRoleRoutingTests::test_unverified_model_warning_emitted_on_all_fallbacks`

### B. Verified Only by Reading (Not Backed by Automated Tests)
The following items were verified by code and file inspection only, not by automated tests:
- **UI Error Banner & Button DOM Rendering:** Visual rendering of the error banner in the browser DOM and disabling of the Launch button when `/api/run` returns 400.
- **Double-Start Browser Handling:** In-browser toast alert on HTTP 409 conflict.
- **WCAG AA Contrast Compliance:** Color contrast ratios in `aeolus/ui/static/css/styles.css` were inspected by eye, not verified with an automated accessibility test runner (e.g., axe-core).
- **100% Offline Assets:** Static assets in `aeolus/ui/static/` were checked for absence of external CDN URLs (`http://`, `https://`, `//`), but no network-interception test was executed.
- **Organization Plan Reconciliation:** `docs/AEOLUS_Org_Plan.md` reconciling the 12 agent roles and authority gates was verified by documentation review.

### C. Needs Live Run (Founder Validation Required)
- **Platform Execution Matrix:** Reviewer ran 119 tests on Python 3.12.3 (Linux); founder ran on 3.11.9 (Windows); only 3.11-3.13 counts. Results on Python 3.15 do not count.
- **Live Model API Calls:** Live invocations against Google Gemini, Anthropic Claude, or OpenAI were **NOT** executed because live API keys are not present in this environment (`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` are unset). Must be verified with `python scripts/live_smoke.py`.
- **Doctor 1-Token Model Ping:** Doctor model ping against live endpoints was not run without real API keys.
- **Building Real Tickets on PhantomLayer:** Phase 6 dry run used the scripted mock backend (`demo/script.py`) with hardcoded ticket responses and is **NOT evidence that AEOLUS can build real tickets**. Building real roadmap tickets (e.g., `R0-PWR`, `R0-SIG`) with a live model on PhantomLayer is unverified and requires a live run with real API keys.
- **Docker / Podman Sandbox Isolation:** Containerized sandbox execution (`--sandbox docker`) requires Docker Desktop or Podman installed and running.

---

## 3. CLI Reference & New Subcommands

| Command | Description |
|---|---|
| `aeolus doctor` | Pre-flight diagnostics: checks Python version, API key presence (never printed), model connectivity, git tree cleanliness, spec file sizes, and external tools (`pytest`, `ruff`, `docker`, `pocket_trk`, `gnss-sdr`). |
| `aeolus cost` | Inspects token consumption, currency costs, and hard budget caps per ticket, role, and provider. |
| `aeolus specs add <pdf\|txt> --name <NAME>` | Ingests real PDF or text ICDs, extracting text, section anchors, and tables with SHA256 integrity verification. |
| `aeolus run --project <DIR> --resume` | Resumes an interrupted run idempotently from the ledger. |
| `aeolus run --project <DIR> --git` | Enables isolated per-ticket git worktrees and branching on `aeolus/dev`. |
| `aeolus run --project <DIR> --sandbox docker` | Executes build sandboxes inside isolated Docker or Podman containers. |

---

## 4. Supported LLM Backends

AEOLUS supports multiple model providers:

| Provider | Environment Variable | Flag Example |
|---|---|---|
| **Google Gemini** | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | `--backend gemini --model gemini-2.5-flash` |
| **Anthropic Claude** | `ANTHROPIC_API_KEY` | `--backend anthropic --model claude-sonnet-5-5` |
| **OpenAI / DeepSeek** | `OPENAI_API_KEY` | `--backend openai --model gpt-4o` |
| **Local Models (Ollama)** | `OPENAI_BASE_URL=http://localhost:11434/v1` | `--backend openai --model llama3` |
| **Scripted / Offline** | None required | `--backend scripted` |

By default (`--backend auto`), AEOLUS automatically detects whichever key is present in your environment.

---

## 5. Using AEOLUS with PhantomLayer

### Step 1: Initialize in your PhantomLayer project
```powershell
aeolus init --project C:\Users\ADMIN\PhantomLayer
```
This creates `.aeolus/` containing:
- `roadmap.json` (the complete 28-ticket R0-R5 release graph).
- `specs/` (pre-populated with `IS-GPS-200N.txt`, `IRNSS-SPS-ICD.txt`, `SigMF.md`, and `VITA-49.txt`).

### Step 2: Run a release
```powershell
# Set your model provider key, e.g.:
$env:GEMINI_API_KEY = "your-api-key"

# Run release R0 (or all) with interactive watch mode:
aeolus run --project C:\Users\ADMIN\PhantomLayer --release R0 --watch
```

### Step 3: Handle the Human Digest
Check items queued for your decision (e.g., license reviews, redline profiles, spot checks):
```powershell
aeolus digest --project C:\Users\ADMIN\PhantomLayer
```
Approve or reject decisions asynchronously:
```powershell
aeolus approve <id>
aeolus reject <id>
```

### Step 4: Verify Evidence & Sign Release
Verify the append-only cryptographic ledger and sealed oracle:
```powershell
aeolus verify --project C:\Users\ADMIN\PhantomLayer
```
Trace any requirement down to its tickets, tests, code commits, and reviews:
```powershell
aeolus evidence REQ-GPS-CA-001 --project C:\Users\ADMIN\PhantomLayer
```
Sign a ready release candidate:
```powershell
aeolus sign --project C:\Users\ADMIN\PhantomLayer --release R0 --key your-ed25519-key.pem
```

---

## 6. Multi-Agent Roster

| Agent | Responsibility | Output / Handoff |
|---|---|---|
| **Marshal** | Deterministic scheduler; ticket order, concurrency, and release gating | Work Packet -> Spec Analyst |
| **Spec Analyst** | Analyzes ICDs (IS-GPS-200, IRNSS, etc.); generates requirements & KATs | Sealed Oracle tests -> Architect |
| **Architect** | Enforces interfaces (`SkyQuery`/`SkyAnswer`), licenses, and boundaries | Interface specs -> Builders |
| **Builders** | Specialized coders (Signals, Sky, Gateway, Service, Store, Desktop) | File patches -> Checker & Guardian |
| **Checker** | Independent verification; runs oracle & regression suites in clean sandboxes | Pass / Fail verdict with logs |
| **Red-Line Guardian** | Charter enforcer (blocks telemetry, RF over-the-air, adaptive attacks) | Hard block -> Founder Digest |
| **Reviewer** | Static analysis, GPL/LGPL license audit, security checks | Approval -> Performance Engineer |
| **Performance** | Measures real-time execution margin (target $\ge 1.5\times$) | Perf report -> Merge |
| **Debugger** | Bisects errors, decomposes tickets, generates mandatory regression tests | Fix task -> Builder |
| **Release & Evidence** | Verifies exit gates, validates determinism, compiles evidence chain | `candidate.json` for signing |
| **Retrospective** | Analyzes failures, proposes playbook rules, validates via replay gate | Promoted playbook rules |
| **Watchdog** | Out-of-band supervisor; prevents infinite loops and budget overruns | Requeue / park |
