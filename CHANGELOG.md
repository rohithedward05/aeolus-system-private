# AEOLUS Engineering Changelog (CHANGELOG.md)

All notable changes to the AEOLUS Autonomous Build System during the production hardening and verification effort are documented in this file.

---

## [Unreleased] - `aeolus-hardening` Branch

### Phase 1: Security Boundaries & Secret Defense (`cf36a12`)
- **Secrets Exclusion:**
  - Hardened `Repo.snapshot` and `Sandbox.build` to exclude `.env*`, `*.pem`, `*.key`, `id_*`, `credentials*`, and `secrets*` via `SECRET_GLOBS` and `is_secret_path()`.
  - Added `.gitignore` to prevent committing secrets or credentials.
  - Implemented safe `.env` file loader in `aeolus/config.py` that never overrides existing environment variables and never logs secret values.
- **Red-Line Guardian Enforcement:**
  - Added AST and string validator `validate_patch` in `aeolus/guards.py` detecting references to `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, or private keys.
  - Guardian immediately halts and parks tickets violating secret red lines as `FC.REDLINE`.
- **UI Protocol Server Hardening (`aeolus/ui/server.py`):**
  - Added per-session random cryptographic hex token required via `X-Aeolus-Token` header on all `/api/*` endpoints.
  - Validated `Host` header to reject DNS rebinding attacks (`127.0.0.1`, `localhost`, `[::1]`).
  - Validated `Origin` header to block cross-origin CSRF attacks.
  - Enforced `Content-Type: application/json` on all POST endpoints; removed wildcard CORS (`Access-Control-Allow-Origin: *`).
  - Added maximum payload cap (`MAX_BODY_SIZE = 64 KB`).
  - Sanitized all error responses to never leak stack traces.
- **LLM Client Hardening (`aeolus/llm.py`):**
  - Migrated Gemini API authentication from URL query parameter (`?key=...`) to `x-goog-api-key` HTTP header.
  - Enabled structured JSON output mode (`responseMimeType: application/json`).
  - Added detection of `finishReason` (`MAX_TOKENS`, `SAFETY`) and empty candidate arrays.
  - Added automatic key redaction in all exception strings and error logs.
  - Implemented 429 rate limit backoff honoring `Retry-After` header.
  - Added `docs/LLM_BACKENDS.md` detailing provider parameters, models, and docs.
- **Regression Tests:** Added `tests/test_security.py` (15 tests passing).

---

### Phase 2: Traceability & Real ICD Specification Ingestion (`7923f11`)
- **Requirement-to-Test Traceability (`aeolus/agents/spec_analyst.py`):**
  - Completely reverted silent test remapping logic. Accept only exact oracle filenames or `name + ".py"`.
  - Added single re-ask retry on bad test names with list of valid fixtures. If still invalid, parks for founder review with `spec_gap`.
- **Feedback Loops for Early Stages (`aeolus/pipeline.py`):**
  - Integrated `_run_stage_with_retry` into `Pipeline` for Spec Analyst and Architect stages.
  - Format/JSON errors trigger up to 2 corrective retries with ledger events (`spec_retry`, `architect_retry`) before parking as `spec_gap` / `arch_gap`.
- **Real Specification Engine (`aeolus/specs.py`, `aeolus/cli.py`):**
  - Removed all 1-2 KB hand-written stubs from package.
  - Implemented `aeolus specs add <pdf|txt> --name <NAME>` with pure-Python PDF extraction supporting CMap CID-keyed font mappings and literal strings.
  - Preserves page boundaries (`--- Page X of Y ---`) and section anchors; flags tables for spot-checks.
  - Computes SHA256 digest and page count metadata.
  - Ingested real specifications: `specs/IS-GPS-200N.txt` (898 KB, 248 pages) and `specs/IRNSS-SPS-ICD.txt` (1.2 MB, 72 pages).
  - Tickets referencing missing specs or specs < 20 KB are strictly parked as `spec_missing`.
- **Regression Tests:** Added `tests/test_integrity.py` (9 tests passing).

---

### Phase 3: Live LLM Engine Capabilities & Budget Guardrails (`b64f212`)
- **Diff-Based Edits Engine (`aeolus/diffs.py`):**
  - Implemented search/replace edit parser supporting `<<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE` blocks, dictionary edits, and unified diffs.
  - Integrated into Builder prompts and sandbox file application (`Repo.apply`, `Sandbox.build`), avoiding whole-file truncation on large modules.
- **Git Worktree Integration (`aeolus/git_integration.py`, `aeolus/cli.py`):**
  - Added `--git` execution mode enforcing clean working tree (`check_clean_tree`).
  - Creates dedicated git worktree and branch `aeolus/ticket/{id}` per ticket; merges on pass, cleans on failure. Retains file-patch mode fallback.
- **Per-Role Model Routing & Independence Gate (`aeolus/llm.py`, `aeolus/agents/checker.py`):**
  - Implemented `RouterLLM` routing model requests per role based on `roles.<role>=<provider>:<model>`.
  - Added loud constitutional warning in `Checker.audit_oracle` and `/api/settings` if Checker shares the same provider/model with Spec Analyst.
- **Cost Accounting, Budgets & Emergency Kill Switch (`aeolus/cost.py`):**
  - Added `CostTracker` with persistent token and USD spend tracking per ticket, role, and provider.
  - Hard per-run ($25.00) and per-day ($100.00) currency caps.
  - Added emergency kill switch (`state/KILL_SWITCH` or `AEOLUS_KILL_SWITCH=1`) immediately blocking model calls when triggered. Added `aeolus cost` CLI inspection command.
- **Container Sandbox (`aeolus/sandbox.py`):**
  - Added `--sandbox docker|podman` mounting oracle read-only with `--network none` and CPU (2.0) / memory (2g) resource limits.
  - Added loud security warning when running in subprocess sandbox mode.
- **Repository Symbols Map (`aeolus/repomap.py`):**
  - Implemented AST index parsing classes, methods, function signatures, docstrings, and imports, capped at 25,000 characters to prevent prompt bloat.
- **Crash-Safe Resume & Idempotence (`aeolus/cli.py`, `aeolus/ledger.py`):**
  - Added `--resume` CLI flag skipping already merged tickets. Added memory deduplication in `Ledger.append` for idempotent replay.
- **Diagnostic Doctor Tool (`aeolus/doctor.py`, `aeolus/cli.py`):**
  - Implemented `aeolus doctor` CLI command diagnosing Python, API key status, 1-token model ping, git cleanliness, spec sizes, and external tools.
- **Live Smoke Script (`scripts/live_smoke.py`):**
  - Standalone script for founder verification of live API keys and cost accounting.
- **Regression Tests:** Added `tests/test_engine_live.py` (13 tests passing).

---

### Phase 4: UI/UX Overhaul & Modular Architecture (`4bf87a1`)
- **UI Modularization (`aeolus/ui/static/`):**
  - Restructured monolithic `index.html` into modular components: `css/styles.css`, `js/api.js`, `js/sse.js`, `js/app.js`, and `js/components/`.
  - 100% offline assets; zero external CDN network requests.
  - Light and dark themes conforming to WCAG AA contrast standards (>= 4.5:1).
  - Hash routing (`#overview`, `#pipeline`, `#inbox`, `#releases`, `#evidence`, `#playbooks`, `#settings`, `#terminal`, `#radar`).
- **Remediation of "Launch R0 Build Option Is Not Working":**
  - Centralized requests in `apiFetch`, automatically injecting `X-Aeolus-Token` session token on all calls.
  - Added double-start protection in `PipelineManager`, returning HTTP 409 Conflict if a run is already in progress.
  - Added pre-flight health gate in `/api/run` halting execution with HTTP 400 and clear guidance if API keys are missing on non-demo projects.
  - Added Stop, Pause, and Resume controls (`POST /api/stop`, `POST /api/pause`, `POST /api/resume`).
  - Added "Approve & continue" in Founder Inbox immediately unparking and resuming ticket cycles.
- **Dynamic Multi-Agent Telemetry & Illustrative Badging:**
  - Real agent statuses (`idle`, `working on <ticket>`, `blocked`, `watching`), last action from ledger, tokens used, and USD spend.
  - Badged Sky Radar and Signal Lab outputs prominently with `⚠️ ILLUSTRATIVE - not engine data`.
  - Added interactive Ticket Drawer for deep inspection (requirements, oracle fixtures, patch diffs, ledger timeline, debugger triage).
  - Added visual unbroken cryptographic hash chain in Evidence tab.
  - Added version history, diff viewer, and rollback button in Playbooks tab.
  - Upgraded SSE broadcaster with sequential IDs (`id: <seq>`), ring buffer replaying missed events (`Last-Event-ID`), and live status indicator dot.
- **Regression Tests:** Added `tests/test_ui.py` (16 tests passing).

---

### Phase 5: Governance & Multi-Agent Org Plan Reconciliation (`46e7492`)
- **Governance Plan (`docs/AEOLUS_Org_Plan.md`):**
  - Documented complete multi-agent governance plan across all 12 roles (Marshal, Spec Analyst, Architect, Builder, Checker, Red-Line Guardian, Reviewer, Performance, Debugger, Release, Retrospective, Watchdog).
  - Confirmed strict separation between immutable constitutional roles and tunable roles.
  - Reconciled review gates, retry limits, and model independence constraints without weakening Charter red lines.

---

### Phase 6: Dry Run on PhantomLayer Copy & Layout Resolution
- **Safe Dry Run on Copy:**
  - Cloned live repository to isolated copy `C:\Users\ADMIN\PhantomLayer_dryrun_copy`. Original live repo `C:\Users\ADMIN\PhantomLayer` was completely untouched.
  - Executed ticket `R0-PWR` with `parallel=1` end-to-end.
- **Defects Identified & Fixed During Dry Run:**
  1. *Checker Audit Question NoneType Error:* Fixed `TypeError: argument of type 'NoneType' is not a container or iterable` in `Checker.audit_oracle` when KAT files lack a `"question"` field.
  2. *Checker Audit Ticket Scoping:* Scoped `Checker.audit_oracle` to audit only KAT fixtures associated with the active ticket, preventing unrelated KAT failures from parking innocent tickets.
  3. *Package Layout Resolution (`src/phantomlayer`):* Added transparent path resolution in `Repo.read`, `Repo.apply`, and `Sandbox.build` detecting `src/` package layouts so builds targeting `phantomlayer/...` correctly map to `src/phantomlayer/...`.
  4. *Oracle Bytecode Cache Filtering:* Updated `Oracle.verify` to ignore transient Python bytecode caches (`__pycache__` and `*.pyc`/`*.pyo`), preventing false `oracle_tamper` blocks.
- **Dry Run Clarification & Verification Outcome:**
  - The dry run was run against the scripted fake model (`demo/script.py`) with hardcoded ticket responses and is **NOT evidence that AEOLUS can build real tickets**. All hardcoding for `R0-PWR` and unsourced `-159.0` dBW values have been stripped from `demo/script.py`. Real ticket execution on PhantomLayer is moved to the unverified/needs-live-run list.
  - The dry run verified mechanical pipeline mechanics: package layout resolution for `src/` and bytecode cache exclusion in `Oracle.verify`.
- **Regression Tests:** Added `tests/test_dryrun.py` (4 tests passing).
