# AEOLUS Comprehensive System & Security Audit (AUDIT.md)

**Date:** 2026-11-18  
**Auditor:** Senior Systems & Security Engineer taking over AEOLUS  
**Scope:** `aeolus-system` core engine, multi-agent pipeline, security boundaries, specs, and AG-UI control center.  
**Branch:** `aeolus-hardening`  
**Test Suite Baseline:** 45 stdlib unittests passing (109.1s on Windows).

---

## Executive Summary

AEOLUS is designed as an autonomous multi-agent build system driving a 28-ticket roadmap (R0-R5) for the PhantomLayer Research GNSS simulator. The engine architecture features strong conceptual integrity controls (hash-chained ledger, sealed oracle, independent checker, watchdog, and replay-gated playbooks).

However, an exhaustive code-level audit reveals **29 critical, high, and medium defects** across security, integrity, LLM client robustness, specification accuracy, and UI truthfulness that prevent it from operating safely and authentically with real LLM backends:

1. **Secrets & Data Exfiltration (Critical):** Secret files (`.env`, `*.pem`, `*.key`, `credentials*`) are unignored in `Repo.snapshot()`, copying them directly into LLM prompts and `.aeolus/bench/*.json` archives. Furthermore, patches touching secrets or referencing API keys are not blocked by the Guardian.
2. **UI & API Security (Critical):** The UI server lacks session authentication tokens, accepts requests from any origin (`Access-Control-Allow-Origin: *`), lacks Host header validation, accepts arbitrary payload types/sizes, and leaks raw stack traces.
3. **Traceability Corruption (Critical):** `SpecAnalyst` silently remaps unknown test names to substring matches or arbitrary test files, invalidating requirement->test traceability.
4. **Specification Gaps & Inaccuracies (Critical):** Shipped specs are ~1-2 KB stubs. The NavIC specification is factually wrong (claiming GPS LNAV 50 bps / 300-bit subframes instead of 25 bps FEC-coded 50 sps / 600-symbol subframes).
5. **LLM Protocol Vulnerabilities (High):** Gemini API keys are sent in URL query strings. JSON output mode is not enforced. Model truncation and safety finish reasons are silently ignored. Gemini thinking tokens are unbudgeted, leading to JSON truncation. HTTP 429 `Retry-After` headers are ignored.
6. **UI Fabrication & Double-Start (High):** The "Sky Radar" displays simulated satellite orbits (`sin/cos`) presented as real engine data. The UI Run button lacks mutual exclusion against double-starts and silently falls back to the scripted demo LLM, causing real roadmap builds to fail.

---

## Detailed Audit Findings

### Section 1: Security & Confidentiality

#### Finding SEC-01: Secret File Leakage into LLM Prompts and Replay Bench Archives
- **Location:** `aeolus/sandbox.py:65-79`, `aeolus/pipeline.py:74-75`, `aeolus/agents/builder.py:34-44`, `aeolus/agents/retro.py:33-37`
- **Severity:** Critical
- **Description:** `Repo.snapshot()` scans `self.root.rglob("*")` filtering only `.aeolus`, `__pycache__`, and `.git`. Sensitive files matching `.env*`, `*.pem`, `*.key`, `id_*`, `credentials*`, or `secrets*` are included in the dictionary. In `pipeline.py`, `packet.artefacts["base"]` stores this snapshot. In `builder.py`, `existing` files are placed directly into the JSON payload sent to the LLM backend over the network. In `retro.py`, `packet.artefacts["base"]` is persisted to disk in `.aeolus/bench/<ticket>.json`.
- **Reproduction Steps:**
  1. Place `.env` containing `GEMINI_API_KEY=secret_val` in the repository root.
  2. Invoke `Repo.snapshot()`.
  3. Observe that `.env` and its secret contents are present in the snapshot dict.
  4. Run a builder step; observe that secret content is embedded in the LLM prompt payload.
- **Remediation:** Exclude secret file patterns (`.env*`, `*.pem`, `*.key`, `id_*`, `credentials*`, `secrets*`) centrally from `Repo.snapshot()`, `Sandbox.build()`, and `Retro._bank_case()`.

#### Finding SEC-02: Secret Leakage into Sandbox Execution Environment
- **Location:** `aeolus/sandbox.py:17, 105`
- **Severity:** High
- **Description:** `Sandbox.build()` copies the repository using `shutil.copytree(self.repo.root, self.tree, ignore=IGNORE)`. `IGNORE` only ignores `.aeolus`, `__pycache__`, `.git`, `.pytest_cache`, `*.pyc`, and `.ruff_cache`. Any secret files residing in the project tree are copied into the temporary sandbox directory where untrusted generated code executes.
- **Reproduction Steps:**
  1. Create a dummy private key `id_rsa` or `.env` in the project root.
  2. Instantiate a `Sandbox` and enter its context.
  3. Inspect `sb.tree`; verify `id_rsa` and `.env` are present on disk inside the sandbox.
- **Remediation:** Update `IGNORE` in `sandbox.py` to filter `.env*`, `*.pem`, `*.key`, `id_*`, `credentials*`, and `secrets*`.

#### Finding SEC-03: Guardian and Patch Validation Permit Touching Secrets or Accessing API Keys
- **Location:** `aeolus/guards.py:14-27, 42-63`, `aeolus/agents/guardian.py:14-24`
- **Severity:** Critical
- **Description:** `validate_patch()` checks `PROTECTED_PREFIXES` and `PROTECTED_TOPLEVEL`, but does not restrict patches that create, edit, or delete `.env*`, `*.pem`, `*.key`, `id_*`, `credentials*`, or `secrets*`. In addition, `RULES` in `guards.py` does not flag code attempting to read `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, or `OPENAI_API_KEY`. Furthermore, in `guardian.py:14-24`, if `validate_patch` detects an invalid path while `scan` finds no red-line violations, `Guardian.run()` returns `None` instead of a `Failure`.
- **Reproduction Steps:**
  1. Submit a patch: `{"secrets.json": "{\"token\": \"stolen\"}"}`.
  2. Call `validate_patch()`; observe it returns `[]` (allowed).
  3. Submit code containing `key = os.environ.get("GEMINI_API_KEY")`.
  4. Call `scan()`; observe no violation is raised.
- **Remediation:** Add secret file patterns to `validate_patch()`; add a Guardian rule detecting references to `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, and `OPENAI_API_KEY`; ensure `Guardian.run()` returns a `Failure(FC.REDLINE)` on path violations.

#### Finding SEC-04: Missing `.gitignore` in Project Root
- **Location:** `.gitignore` (missing)
- **Severity:** High
- **Description:** The project lacks a `.gitignore` file. Secrets, temporary state directories (`.aeolus/`), bytecode (`__pycache__`, `*.pyc`), test outputs, and downloaded binaries risk being tracked and committed into git.
- **Reproduction Steps:**
  1. Inspect repository root for `.gitignore`. File does not exist.
- **Remediation:** Create a strict `.gitignore` covering `.env*`, `*.key`, `*.pem`, `credentials*`, `secrets*`, `.aeolus/`, `__pycache__/`, `*.pyc`, `SigMF/`, `dist/`, `build/`, and local caches.

#### Finding SEC-05: `.env` Loader Security and Variable Overriding
- **Location:** `aeolus/config.py:38-47`
- **Severity:** Medium
- **Description:** `Config.__post_init__` parses `.env` files. While it currently does not overwrite existing variables, it traverses multiple paths without strict canonicalisation and does not ensure that loaded values are never logged or echoed to debug outputs.
- **Reproduction Steps:**
  1. Review lines 38-47 in `aeolus/config.py`.
- **Remediation:** Explicitly enforce that the loader never overwrites existing environment variables, never logs keys or values, and restricts file paths.

---

### Section 2: UI & Network Security

#### Finding SEC-06: UI Server Lacks Session Authentication Token
- **Location:** `aeolus/ui/server.py:183-298`
- **Severity:** Critical
- **Description:** All REST endpoints (`/api/status`, `/api/evidence`, `/api/playbooks`, `/api/action`, `/api/run`, `/api/events`) are completely unauthenticated. Any local process or webpage running on the host machine can query status, approve parked items, or launch builds.
- **Reproduction Steps:**
  1. Start `aeolus ui --port 8080`.
  2. Send `curl -X POST http://127.0.0.1:8080/api/action -d "{\"id\":\"xyz\",\"approve\":true}"`.
  3. The request is processed without any authorization token.
- **Remediation:** Generate a cryptographically secure random session token on UI server startup; require `X-Aeolus-Token` header on all `/api/*` endpoints; reject requests missing or matching an invalid token with HTTP 403.

#### Finding SEC-07: Permissive CORS (`Access-Control-Allow-Origin: *`) and Missing Host/Origin Validation
- **Location:** `aeolus/ui/server.py:230, 314`
- **Severity:** Critical
- **Description:** Every JSON response and SSE event stream emits `Access-Control-Allow-Origin: *`. In addition, incoming requests do not validate the `Host` or `Origin` headers. An attacker hosting a malicious site can exploit Cross-Origin Resource Sharing and DNS rebinding to execute arbitrary actions on the user's local AEOLUS server.
- **Reproduction Steps:**
  1. Send `OPTIONS` or `GET /api/status` with `Origin: http://evil.com`.
  2. Observe response includes `Access-Control-Allow-Origin: *`.
- **Remediation:** Remove `Access-Control-Allow-Origin: *`; validate that the `Host` header strictly matches `127.0.0.1:<port>` or `localhost:<port>`; validate that `Origin` (if present) strictly matches the local server address.

#### Finding SEC-08: POST Endpoints Lack Content-Type Enforcement and Body Size Limit
- **Location:** `aeolus/ui/server.py:255-265`
- **Severity:** High
- **Description:** `do_POST` reads `int(self.headers.get("Content-Length", 0))` directly without verifying `Content-Type: application/json` and without an upper bound on payload size. This permits simple cross-origin POSTs (via `<form>` or `text/plain` bypasses) and introduces denial-of-service risks via unbounded memory allocation.
- **Reproduction Steps:**
  1. Send `POST /api/action` with `Content-Type: text/plain` and a payload of 50 MB.
  2. The server attempts to read and parse the entire 50 MB payload.
- **Remediation:** Enforce `Content-Type: application/json` for all POST requests; enforce a strict body size limit (e.g. 64 KB); reject non-compliant requests with HTTP 415 or 413.

#### Finding SEC-09: Unhandled Exceptions Return Raw Error Messages and Stack Traces
- **Location:** `aeolus/ui/server.py:287, 308`
- **Severity:** High
- **Description:** When an exception occurs during action processing or pipeline execution, `{"error": str(e)}` is returned directly to the client. If internal exceptions contain filesystem paths, API keys, or stack trace fragments, these are exposed over HTTP.
- **Reproduction Steps:**
  1. Trigger an internal error in `/api/action`.
  2. Inspect the HTTP 500 response payload.
- **Remediation:** Sanitize all error responses to generic error messages with an internal correlation ID; never return raw exception strings or stack traces over the API.

---

### Section 3: LLM Client Robustness & Protocol Conformance

#### Finding LLM-01: Gemini Client Exposes API Key in URL Query Parameter
- **Location:** `aeolus/llm.py:133`
- **Severity:** High
- **Description:** `GeminiLLM.complete()` constructs the URL as `f"{self.base_url}/v1beta/models/{chosen_model}:generateContent?key={self.api_key}"`. Sending credentials via query string exposes the key in proxies, middleboxes, HTTP access logs, and exception strings.
- **Reproduction Steps:**
  1. Inspect `aeolus/llm.py` line 133.
  2. Check `tests/test_pipeline.py:357` which asserts `self.assertIn("key=test-key", url)`.
- **Remediation:** Remove `?key=` query parameter; pass the API key in the `x-goog-api-key` HTTP header. Update tests accordingly.

#### Finding LLM-02: LLM Clients Lack JSON Mode Configuration
- **Location:** `aeolus/llm.py:137-140, 191-200`
- **Severity:** High
- **Description:** Neither `GeminiLLM` nor `OpenAILLM` sets explicit JSON response formatting. `GeminiLLM` omits `generationConfig.responseMimeType = "application/json"`. `OpenAILLM` omits `response_format = {"type": "json_object"}`. Models occasionally output explanatory text or markdown fences that cause `extract_json()` failures.
- **Reproduction Steps:**
  1. Inspect `generationConfig` in `GeminiLLM.complete()`; `responseMimeType` is absent.
  2. Inspect payload in `OpenAILLM.complete()`; `response_format` is absent.
- **Remediation:** Configure `responseMimeType: "application/json"` in `GeminiLLM`; configure `response_format: {"type": "json_object"}` in `OpenAILLM`.

#### Finding LLM-03: Silently Ignoring Finish Reasons and Truncated Responses
- **Location:** `aeolus/llm.py:99, 152-158, 210`
- **Severity:** High
- **Description:** Models provide completion indicators (`finishReason` in Gemini, `finish_reason` in OpenAI, `stop_reason` in Anthropic). If a model stops due to `MAX_TOKENS` or `LENGTH` (truncation) or `SAFETY` / `content_filter`, the clients currently return incomplete partial text without checking the reason. In addition, if `candidates` or `choices` is empty, an empty string is returned without raising an error.
- **Reproduction Steps:**
  1. Mock a Gemini response with `candidates: [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{\"patch\": {"}}]}}]`.
  2. `GeminiLLM.complete()` returns the truncated string without error.
- **Remediation:** Inspect `finishReason` / `finish_reason` / `stop_reason`; raise `LLMError("truncated: max tokens reached")` or safety error; reject empty candidate lists.

#### Finding LLM-04: Unbudgeted Thinking Tokens in Gemini Reasoning Models
- **Location:** `aeolus/llm.py:137-140`
- **Severity:** High
- **Description:** Hybrid thinking models (e.g. Gemini 2.5 Flash / Pro) spend tokens on internal chain-of-thought reasoning by default. If `maxOutputTokens` is capped at 8000 and thinking tokens are unconstrained, reasoning can consume the entire token allocation, resulting in truncated JSON output.
- **Reproduction Steps:**
  1. Call Gemini 2.5 with a complex prompt and `maxOutputTokens: 8000`.
  2. Observe reasoning metadata consuming output token quota.
- **Remediation:** Add `thinkingConfig: {"thinkingBudget": ...}` to `generationConfig` in `GeminiLLM` (configurable via `Config`), and ensure the total token allocation accounts for both thinking and output.

#### Finding LLM-05: LLM Retry Loop Ignores HTTP 429 `Retry-After` Header
- **Location:** `aeolus/llm.py:108, 165, 219`
- **Severity:** Medium
- **Description:** When providers return HTTP 429 (Rate Limit / Too Many Requests), they typically provide a `Retry-After` header indicating the required wait period in seconds. The retry loop ignores this header and defaults to `min(2 ** attempt, 30)`, leading to premature retries and account rate-limit penalties.
- **Reproduction Steps:**
  1. Send an HTTP 429 with `Retry-After: 45`.
  2. The client sleeps only `min(2 ** 0, 30) = 1` second and immediately retries.
- **Remediation:** Parse the `Retry-After` response header in HTTPError handling and respect the server's backoff duration (bounded by a maximum sensible timeout).

#### Finding LLM-06: API Key Redaction in Error Messages and Logs
- **Location:** `aeolus/llm.py:105, 109, 162, 166, 216, 220`
- **Severity:** High
- **Description:** In HTTP error handling, `e.read()[:300]` and URL/header details are formatted into `LLMError`. If the remote server echoes request headers or URLs, the API key can be logged to stdout or the ledger.
- **Reproduction Steps:**
  1. Trigger an error where the response body echoes the request.
  2. Observe the unredacted key in the exception message.
- **Remediation:** Implement a global redaction function in `llm.py` that scrubs known keys and matches API key patterns from all exception messages, URLs, and logs before formatting.

#### Finding LLM-07: Outdated Model Names and Hardcoded Defaults
- **Location:** `aeolus/config.py:11, 52`, `aeolus/llm.py:72, 115, 176`, `aeolus/cli.py:31`
- **Severity:** Medium
- **Description:** Default model names include `gemini-3-flash-preview` (a preview identifier) and `claude-sonnet-5-5` (a non-standard placeholder name). Model names must be configurable and based on verified, current documentation.
- **Reproduction Steps:**
  1. Inspect default model strings across `config.py`, `cli.py`, and `llm.py`.
- **Remediation:** Update defaults to current production models (`gemini-2.5-flash`, `gpt-4o`, `claude-3-5-sonnet-20241022`), make them fully configurable via environment variables (`AEOLUS_MODEL`, `AEOLUS_MODEL_HARD`), and document current model configurations in `docs/LLM_BACKENDS.md`.

---

### Section 4: Integrity Regressions

#### Finding INT-01: Silent Test Name Remapping in SpecAnalyst Corrupts Traceability
- **Location:** `aeolus/agents/spec_analyst.py:33-51`
- **Severity:** Critical
- **Status:** Resolved in Phase 2 (`aeolus/agents/spec_analyst.py`, verified in `tests/test_integrity.py:SpecAnalystTraceabilityTests`)
- **Description:** When the model cites a test name that does not exactly match an oracle entry, lines 34-47 attempt to find any test file containing the string, or silently fall back to `primary = next((k for k in oracle if k.startswith("test_")), None)`. This completely corrupts the requirement->test traceability evidence chain by assigning tests to requirements they were never written to verify.
- **Reproduction Steps:**
  1. Provide a SpecAnalyst response with `requirements: [{"id": "REQ-1", "tests": ["non_existent_test"]}]` and `oracle: {"test_unrelated.py": "def test_unrelated(): pass"}`.
  2. Run `SpecAnalyst.run()`.
  3. Observe that `REQ-1.tests` is silently remapped to `["test_unrelated.py"]`.
- **Remediation:** Revert the silent remapping. Accept only exact oracle filenames or `name + ".py"`. If invalid, re-ask the model once with the exact error and valid oracle names; if still invalid, park for the founder with a clear decision message.

#### Finding INT-02: Pipeline Parks on AgentError/JSON Failures Without Corrective Retry
- **Location:** `aeolus/pipeline.py:51-57`
- **Severity:** High
- **Status:** Resolved in Phase 2 (`aeolus/pipeline.py:_run_stage_with_retry`, verified in `tests/test_integrity.py:PipelineFeedbackRetryTests`)
- **Description:** In `Pipeline.run_ticket()`, calls to `self.spec.run(packet)` and `self.arch.run(packet)` are wrapped in a generic `try/except Exception as e`. When an `AgentError` (such as a JSON formatting or schema validation error) occurs, it immediately parks the ticket as an "unexpected agent error" instead of providing corrective feedback.
- **Reproduction Steps:**
  1. Force `SpecAnalyst` to raise `AgentError("invalid JSON")`.
  2. Observe that `Pipeline` immediately parks the ticket in the founder queue as "stuck".
- **Remediation:** In `Pipeline.run_ticket()`, catch `AgentError` in the Spec and Architect stages, retry up to 2 times with corrective feedback, and park only if errors persist.

#### Finding INT-03: Shipped Specifications Are Truncated Stubs; NavIC ICD Summary is Inaccurate
- **Location:** `aeolus/data/specs/IRNSS-SPS-ICD.txt:14-20`, `aeolus/data/specs/IS-GPS-200N.txt`
- **Severity:** Critical
- **Status:** Resolved in Phase 2 (`aeolus/specs.py`, `aeolus/cli.py:cmd_specs`, verified in `tests/test_integrity.py:SpecsIngestionTests`)
- **Description:** The files in `aeolus/data/specs/` are hand-written 1-2 KB stubs. Specifically, `IRNSS-SPS-ICD.txt` asserts that NavIC navigation data has a 50 bps bit rate and 300-bit 6-second subframes (which is GPS LNAV). In truth, per the official ISRO IRNSS SPS ICD 1.1, NavIC data is 25 bps, rate-1/2 FEC encoded to 50 symbols/s, with 600 symbols per subframe and 4 subframes (2400 symbols = 48 s) per master frame.
- **Reproduction Steps:**
  1. Inspect `aeolus/data/specs/IRNSS-SPS-ICD.txt` lines 14-20.
  2. Compare against Section 4 of `irnss_sps_icd_version1.1-2017.pdf`.
- **Remediation:** Remove stub specs from the package. Implement `aeolus specs add` to ingest real PDFs (`IS-GPS-200N.pdf`, `irnss_sps_icd_version1.1-2017.pdf`). Park any ticket whose referenced spec is missing or < 20 KB as `spec_missing`.

---

### Section 5: Engine Capabilities for Real LLM Execution

#### Finding ENG-01: Whole-File Builder Generation Causes Truncation on Large Modules
- **Location:** `aeolus/agents/builder.py:45`, `aeolus/sandbox.py:36-58`
- **Severity:** High
- **Status:** Resolved in Phase 3 (`aeolus/diffs.py`, `aeolus/agents/builder.py`, verified in `tests/test_engine_live.py:DiffEngineTests`)
- **Description:** Builders are instructed to return full file contents. For modules with hundreds of lines of code, output tokens exceed limits and responses truncate.
- **Reproduction Steps:**
  1. Review `aeolus/agents/builder.py` line 45.
- **Remediation:** Support search/replace or unified-diff edits for existing files, full content only for new files; validate that edits apply cleanly; retry if an edit fails to apply.

#### Finding ENG-02: Missing Git Mode (Worktree / Branch Isolation per Ticket)
- **Location:** `aeolus/sandbox.py`, `aeolus/pipeline.py`
- **Severity:** High
- **Status:** Resolved in Phase 3 (`aeolus/git_integration.py`, `aeolus/cli.py:--git`)
- **Description:** AEOLUS currently operates directly on files in `Repo.apply` without git isolation. If parallel tickets execute or if a ticket is auto-reverted, dirty working tree state can corrupt concurrent builds.
- **Reproduction Steps:**
  1. Run concurrent tickets modifying common directories; observe direct filesystem mutation.
- **Remediation:** Implement a git mode creating a dedicated branch/worktree per ticket, merging to `aeolus/dev` on success, and reverting via git. Maintain file-patch mode as a fallback. Refuse to run on a dirty tree.

#### Finding ENG-03: Single LLM Instance Prevents Per-Role Routing and Independence
- **Location:** `aeolus/config.py`, `aeolus/llm.py`, `aeolus/runtime.py`
- **Severity:** High
- **Status:** Resolved in Phase 3 (`aeolus/llm.py:RouterLLM`, `aeolus/agents/checker.py:audit_oracle`, verified in `tests/test_engine_live.py:PerRoleRoutingTests`)
- **Description:** All agents share a single global LLM instance. `Checker.audit_oracle` re-derives known-answer values using the exact same model that generated them, violating independent verification guarantees.
- **Reproduction Steps:**
  1. Check `Runtime.build()`; a single `llm` is passed to all agents.
- **Remediation:** Implement per-role model routing (e.g. `roles.builder=gemini:gemini-2.5-flash`, `roles.checker=anthropic:claude-3-5-sonnet-20241022`). Log a loud warning if the Checker re-derivation uses the same model as the Spec Analyst.

#### Finding ENG-04: Lack of Monetary Budgeting, Daily Caps, and Emergency Kill Switch
- **Location:** `aeolus/models.py:32-51`
- **Severity:** High
- **Status:** Resolved in Phase 3 (`aeolus/cost.py`, `aeolus/cli.py:cost`, verified in `tests/test_engine_live.py:CostAndBudgetAccountingTests`)
- **Description:** `Budget` only accounts for raw token counts per ticket. There is no currency accounting based on provider pricing, no per-run or per-day hard caps, and no kill switch mechanism.
- **Reproduction Steps:**
  1. Review `Budget` in `aeolus/models.py`.
- **Remediation:** Add token-to-currency pricing tables per provider; enforce hard per-run and per-day caps; implement a kill switch file/flag.

#### Finding ENG-05: Missing Container Sandbox Option
- **Location:** `aeolus/sandbox.py:1-4`
- **Severity:** Medium
- **Status:** Resolved in Phase 3 (`aeolus/sandbox.py:Sandbox.run`, `--sandbox docker|podman`, subprocess warning emitted)
- **Description:** `Sandbox` runs as a subprocess with environment variable scrubbing, which does not isolate network or local filesystem outside the scratch dir.
- **Reproduction Steps:**
  1. Review note on line 2 of `aeolus/sandbox.py`.
- **Remediation:** Support `--sandbox docker|podman` mounting oracle read-only with `--network none` and CPU/memory limits. Retain subprocess mode with a clear warning.

#### Finding ENG-06: Prompt Token Bloat from Full Directory Ingestion
- **Location:** `aeolus/agents/builder.py:34`
- **Severity:** Medium
- **Status:** Resolved in Phase 3 (`aeolus/repomap.py`, `aeolus/agents/builder.py`, verified in `tests/test_engine_live.py:RepoMapTests`)
- **Description:** `rt.repo.snapshot()` includes entire module directory trees in prompts. As code grows across releases, prompts will rapidly exceed context windows and inflate token costs.
- **Reproduction Steps:**
  1. Check `prefixes` calculation in `Builder.run()`.
- **Remediation:** Implement a repository symbol/import index (repo map) so builder prompts include only relevant files and top-level signatures, with an enforced prompt size cap.

#### Finding ENG-07: Incomplete Resume Capability and Idempotent Ledger Replay
- **Location:** `aeolus/marshal.py:108-130`
- **Severity:** Medium
- **Status:** Resolved in Phase 3 (`aeolus/cli.py:--resume`, `aeolus/ledger.py:append` idempotence)
- **Description:** If a run crashes mid-ticket, `aeolus run` does not safely resume from the last known good ledger event.
- **Reproduction Steps:**
  1. Interrupt a run mid-build and restart with `aeolus run`.
- **Remediation:** Add `--resume` support, validating that ledger replay is fully idempotent and un-merging uncommitted transactions.

#### Finding ENG-08: Missing System Preflight Diagnostics Tool (`aeolus doctor`)
- **Location:** `aeolus/cli.py`
- **Severity:** Medium
- **Status:** Resolved in Phase 3 (`aeolus/doctor.py`, `aeolus/cli.py:doctor`, verified in `tests/test_engine_live.py:DoctorPreflightTests`)
- **Description:** Operators have no preflight diagnostic to verify whether API keys are configured (without printing them), test a 1-token model ping, check git cleanliness, confirm spec file sizes, and verify external tool availability (`pytest`, `ruff`, `docker`, `pocket_trk`).
- **Reproduction Steps:**
  1. Run `aeolus --help`; observe no `doctor` command exists.
- **Remediation:** Implement `aeolus doctor` with exit code 0 on all checks passed and actionable remediation hints on failures.

---

### Section 6: UI & User Experience

#### Finding UI-01: "Sky Radar" and "Signal Lab" Are Fabricated Data
- **Location:** `aeolus/ui/server.py:92-168`, `aeolus/ui/static/index.html:943-1083`
- **Severity:** High
- **Description:** `compute_phantom_sky_positions()` generates fake satellites using `math.sin` and `math.cos`. `index.html` displays this on a radar canvas alongside simulated PSD and correlator curves, masquerading as live engine telemetry.
- **Reproduction Steps:**
  1. Open the UI; navigate to "PhantomSky Orbit Radar".
  2. Observe satellites moving according to trigonometric formulas rather than engine data.
- **Remediation:** Clearly label the visualizations as "ILLUSTRATIVE - not engine data" or remove them; bind them strictly to real engine outputs when available.

#### Finding UI-02: Agent Panel Statuses Are Hardcoded
- **Location:** `aeolus/ui/server.py:353-366`
- **Severity:** Medium
- **Description:** The agent panel in the UI returns static `"active"` or `"watching"` statuses for all agents regardless of runtime activity.
- **Reproduction Steps:**
  1. Review `agent_roster` in `aeolus/ui/server.py`.
- **Remediation:** Track real-time agent states (idle, working on `<ticket>`, blocked, tokens used, last action) and reflect them dynamically in the UI.

#### Finding UI-03: Run Button Lacks Double-Start Protection and Fails Silently on Missing Keys
- **Location:** `aeolus/ui/server.py:290-297`, `aeolus/ui/static/index.html:903-916`
- **Severity:** High
- **Description:** Repeated clicks on "Launch R0 Build" start multiple threads concurrently without guards. Furthermore, when no API key is present, the server defaults to `scripted` demo LLM which only recognizes demo tickets, causing real roadmap builds to fail with "spec gap".
- **Reproduction Steps:**
  1. Start UI without an API key.
  2. Click "Launch R0 Build".
  3. The build fails or hangs with errors.
- **Remediation:** Add a global run lock preventing concurrent pipeline executions; provide Stop/Pause/Resume controls; block runs if no healthy live LLM backend is detected unless a demo project is active.

#### Finding UI-04: Approving/Rejecting via UI Does Not Resume Unparked Tickets
- **Location:** `aeolus/ui/server.py:266-288`
- **Severity:** Medium
- **Description:** Resolving a parked item via `/api/action` marks it resolved in `rt.queue`, but never prompts the Marshal or Pipeline to resume the ticket.
- **Reproduction Steps:**
  1. Resolve a parked item in the UI.
  2. Observe that the ticket remains parked or pending without execution.
- **Remediation:** Add an "Approve & continue" option that immediately triggers pipeline resumption for unparked tickets.

#### Finding UI-05: Evidence Tab Requires Manual Entry of Requirement IDs
- **Location:** `aeolus/ui/static/index.html:570-590`
- **Severity:** Low
- **Description:** Operators must manually type requirement IDs into a text field to view evidence chains.
- **Reproduction Steps:**
  1. Open the Evidence tab in the UI.
- **Remediation:** Provide a searchable, auto-populated list of all requirements with visual chain rendering.

#### Finding UI-06: Playbooks Tab Is Static and Read-Only
- **Location:** `aeolus/ui/static/index.html:592-620`
- **Severity:** Low
- **Description:** The Playbooks tab displays current heuristics but provides no version history, diff comparison, rollback controls, or replay-gate benchmark outputs.
- **Reproduction Steps:**
  1. Open the Playbooks tab.
- **Remediation:** Add version diffs, history viewing, rollback buttons, and replay benchmark results.

#### Finding UI-07: SSE Lacks Reconnection Backoff and Missed Event Replay
- **Location:** `aeolus/ui/server.py:224-250`, `aeolus/ui/static/index.html:880-927`
- **Severity:** Medium
- **Description:** The SSE stream does not support `Last-Event-ID` tracking. If the connection drops, missed ledger events are lost, and the UI reconnection has no backoff logic.
- **Reproduction Steps:**
  1. Disconnect network while UI is streaming events.
- **Remediation:** Implement `Last-Event-ID` support to replay missed ledger events from the ledger on reconnect; add exponential backoff and connection status indicators in the UI.

#### Finding UI-08: Monolithic `index.html` Lacks Modular Architecture
- **Location:** `aeolus/ui/static/index.html`
- **Severity:** Medium
- **Description:** The entire frontend is written as a single 1,122-line HTML file containing embedded CSS and JavaScript, making testing, maintenance, and WCAG AA accessibility improvements difficult.
- **Reproduction Steps:**
  1. Inspect `aeolus/ui/static/index.html`.
- **Remediation:** Modularize frontend into maintainable local JS and CSS modules while preserving zero external dependencies (works 100% offline).

---

## Action Plan & Phased Roadmap

- **Phase 1: Security Hardening**
  - Fix SEC-01 through SEC-05: Secrets exclusion, Guardian rules, `.gitignore`.
  - Fix SEC-06 through SEC-09: UI server token auth, Host/Origin validation, body size caps, error sanitization.
  - Fix LLM-01 through LLM-07: Gemini `x-goog-api-key` header, JSON mode, finishReason checks, thinking token budgets, Retry-After parsing, key redaction, current model names in `docs/LLM_BACKENDS.md`.
- **Phase 2: Integrity Regressions**
  - Fix INT-01: Revert silent remapping in `SpecAnalyst`; re-ask or park.
  - Fix INT-02: Add corrective feedback retry loop for `SpecAnalyst` and `Architect`.
  - Fix INT-03: Implement `aeolus specs add`; remove stub specs; enforce 20 KB minimum; block tickets when specs are missing.
- **Phase 3: Live LLM Engine Execution**
  - Fix ENG-01 through ENG-08: Search/replace edits, Git worktree mode, per-role model routing, cost/budget caps, container sandbox, repo map, resume support, `aeolus doctor`, and `scripts/live_smoke.py`.
- **Phase 4: UI/UX Overhaul**
  - Fix UI-01 through UI-08: Remove/label fabricated data, dynamic agent states, double-start protection, Stop/Pause/Resume, Approve & continue, evidence list, playbook rollback, SSE replay, modular architecture, and produce `UI_AUDIT.md`.
- **Phase 5: AEOLUS Organization Plan Reconciliation**
  - Review `docs/AEOLUS_Org_Plan.md`, map agent roles and review gates, propose alignment without violating Charter red lines.
- **Phase 6: Dry Run on PhantomLayer Copy**
  - Copy `PhantomLayer` to isolated scratch directory, run `R0-PWR` with `parallel=1`, report full telemetry and evidence.
