# AEOLUS Engineering Decisions Log (DECISIONS.md)

This log records major technical and architecture decisions taken during the AEOLUS hardening and productionization effort.

---

## Decision 001: Comprehensive Audit Before Code Changes
- **Date:** 2026-11-18
- **Status:** Decided & Executed
- **Context:** Working Rule 1 requires that an audit be performed first, documenting every finding (`file:line`, reproduction steps, severity), with zero code changes before the audit is completed.
- **Decision:** Conducted a comprehensive audit of all core engine modules, security boundaries, multi-agent pipelines, spec ingestion, and UI protocol server. Created `AUDIT.md` containing 29 findings categorized by severity.

## Decision 002: Version Control & Branch Strategy
- **Date:** 2026-11-18
- **Status:** Decided & Executed
- **Context:** Working Rule 2 requires initializing git branch `aeolus-hardening` and committing per phase.
- **Decision:** Initialized git repository, checked out branch `aeolus-hardening`. Commits will be created cleanly after completing each phase's verified deliverables.

## Decision 003: Phased Implementation Sequence
- **Date:** 2026-11-18
- **Status:** Decided
- **Context:** System requires security fixes first, followed by integrity regression fixes, engine live LLM capabilities, UI overhaul, organization plan reconciliation, and finally a dry run on a copy of PhantomLayer.
- **Decision:** Execute Phase 1 (Security: Secrets, UI server auth, LLM client hardening) -> Phase 2 (Integrity regressions & Specs) -> Phase 3 (Engine live model support & doctor) -> Phase 4 (UI overhaul) -> Phase 5 (Org reconciliation) -> Phase 6 (Dry run).

## Decision 004: Requirement-to-Test Traceability & Strict Oracle Validation
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 2)
- **Context:** `SpecAnalyst` previously silently remapped unknown test names to any file containing the string or to the first test file, corrupting traceability.
- **Decision:** Reverted silent remapping entirely. Accept only exact oracle filenames or `name + ".py"`. If invalid, re-ask the model once with the exact error and list of valid oracle names. If still invalid on the second reply, park the ticket for founder review with kind `spec_gap`.

## Decision 005: Pipeline Feedback Loops for Early Stages
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 2)
- **Context:** JSON parsing errors or format issues (`AgentError`) in Spec Analyst and Architect stages previously caused unhandled crashes parked as "unexpected agent error".
- **Decision:** Wrapped `SpecAnalyst` and `Architect` execution in `_run_stage_with_retry` with a maximum of 2 retries. Retries log ledger events (`spec_retry`, `architect_retry`). If retries are exhausted, the ticket is gracefully parked as `spec_gap` / `arch_gap`.

## Decision 006: Pure-Python Specification Ingestion & Stub Removal
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 2)
- **Context:** Hand-written stub specs in `aeolus/data/specs` were 1-2 KB and inaccurate (e.g., IRNSS nav data stub claimed 50 bps / 300-bit subframes rather than real 25 bps / 50 sps FEC rate-1/2 600 symbols/subframe). `pdftotext` binary was not present on Windows host.
- **Decision:** Removed all hand-written stubs from `aeolus/data/specs`. Implemented `aeolus specs add <pdf|txt> --name <NAME>` with pure-Python PDF extraction supporting both CMap CID-keyed fonts and literal strings, preserving page boundaries `--- Page X of Y ---` and section anchors, flagging tables for spot-check, and writing metadata (SHA256 and page count). Tickets referencing missing specs or specs < 20 KB are strictly parked as `spec_missing`. Demo mode retains its small demo excerpt only.

## Decision 007: Diff-Based Edits & Unified Diff Patch Application
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 3)
- **Context:** Large files caused whole-file Builder generations to exceed 8000 output tokens and truncate.
- **Decision:** Implemented `aeolus/diffs.py` supporting `<<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE` blocks, dictionary edits `{"edits": [{"search": ..., "replace": ...}]}`, and unified diffs. Full file content is required only for new files.

## Decision 008: Currency Accounting, Hard Spend Caps, and Kill Switch
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 3)
- **Context:** Working with live models requires preventing unexpected financial costs and runaway loops.
- **Decision:** Implemented `aeolus/cost.py` tracking token and USD spend per ticket, role, and provider. Added hard per-run ($25.00 default) and per-day ($100.00 default) caps, plus an emergency kill switch (`state/KILL_SWITCH` or `AEOLUS_KILL_SWITCH=1`) that immediately blocks any model calls when triggered. Added `aeolus cost` CLI inspection command.

## Decision 009: Repository Map (Symbols & Imports Index)
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 3)
- **Context:** Supplying whole directory contents to Builder prompts exhausts prompt token limits.
- **Decision:** Implemented `aeolus/repomap.py` using stdlib `ast` to parse classes, method definitions, function signatures, docstrings, and imports, prioritizing target ticket modules while strictly capping prompt size at 25,000 chars.

## Decision 010: Git Worktree Isolation & Per-Ticket Branching
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 3)
- **Context:** Need safe git isolation per ticket with clean rollback, while retaining file-patch mode fallback.
- **Decision:** Implemented `aeolus/git_integration.py`. If `--git` mode is enabled, it strictly refuses to run on a dirty working tree (`check_clean_tree`). Creates an isolated git worktree and branch `aeolus/ticket/{id}` from `aeolus/dev`, merges to `aeolus/dev` on pass, and removes the worktree and branch on failure.

## Decision 011: Preflight Diagnostic Doctor Tool
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 3)
- **Context:** Live operations require immediate visibility into system readiness before running builds.
- **Decision:** Implemented `aeolus doctor` CLI subcommand (`aeolus/doctor.py`) checking Python version (>= 3.11, tested range 3.11-3.13), API key presence (never logging key values), 1-token model ping, git cleanliness, spec sizes (>= 20 KB), and external tools (`pytest`, `ruff`, `docker`/`podman`, `pocket_trk`, `gnss-sdr`), exiting non-zero with actionable fix hints if critical checks fail.

## Decision 012: UI Modularization & Offline Architectural Design
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 4)
- **Context:** `aeolus/ui/static/index.html` was a monolithic 1,122-line file with inline styles and scripts, making maintainability and testing difficult. The UI also presented simulated Sky Radar data as realistic live engine data without labeling.
- **Decision:** Restructured the frontend into modular local components under `aeolus/ui/static/` (`css/styles.css`, `js/api.js`, `js/sse.js`, `js/app.js`, and `js/components/`). Implemented hash routing (`#overview`, `#pipeline`, `#inbox`, `#releases`, `#evidence`, `#playbooks`, `#settings`, `#terminal`, `#radar`), WCAG AA compliant contrast in light/dark themes, and zero external CDN requests (100% offline assets). Prominently badged Sky Radar and Signal Lab outputs as `ILLUSTRATIVE - not engine data`.
- **Verification Note:** Backend file serving is automated in `tests/test_ui.py::UIServerIntegrationTests::test_static_index_html_served`. WCAG AA contrast compliance and zero external CDN requests were verified by manual code inspection only (no automated browser test runner).

## Decision 013: Remediation of "Launch R0 Build" Failure & Double-Start Protection
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 4)
- **Context:** The user reported: "launch R0 build option is not working". Investigation revealed that requests from the frontend lacked the `X-Aeolus-Token` session token header (causing HTTP 403 Forbidden), unhandled promise rejections gave no UI feedback, there was no protection against double-start concurrent runs, and missing API keys silently fell back to the scripted demo LLM, parking roadmap tickets with bogus "spec gap" errors.
- **Decision:** Centralized client requests through `apiFetch()`, automatically attaching `X-Aeolus-Token`. Added pre-flight credential validation in `check_llm_health()` to halt non-demo execution with HTTP 400 and clear error messages if keys are missing. Added `PipelineManager` with state tracking and atomic locks, returning HTTP 409 Conflict on double-start attempts. Added Stop, Pause, and Resume controls, and "Approve & continue" in Founder Inbox.
- **Verification Note:** Backend HTTP 400 validation (`test_api_run_rejects_missing_keys_on_non_demo_project`) and HTTP 409 double-start rejection (`test_double_start_returns_409`) are verified by unittests. Browser DOM rendering of the error banner and disabled Launch button are verified by reading `aeolus/ui/static/js/app.js` and `api.js`.

## Decision 014: Reconciliation of Multi-Agent Governance & Authority Gates
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 5)
- **Context:** Phase 5 requires reconciling the 12-agent AEOLUS Organization Plan (`Marshal`, `Spec Analyst`, `Architect`, `Builder`, `Checker`, `Red-Line Guardian`, `Reviewer`, `Performance`, `Debugger`, `Release`, `Retrospective`, `Watchdog`) with the codebase, comparing authority limits, review gates, and immutability controls without weakening Charter red lines.
- **Decision:** Documented comprehensive governance plan in `docs/AEOLUS_Org_Plan.md`. Reconciled all agent roles, authority limits, input/output contracts, and review escalation gates. Confirmed strict separation between immutable constitutional roles (Checker, Guardian, Watchdog, Release, Retrospective) and tunable roles (Spec Analyst, Architect, Builder, Reviewer, Performance, Debugger). Verified model independence gate between Spec Analyst and Checker.

## Decision 015: Dry Run on PhantomLayer Copy, `src/` Layout Resolution, and Oracle Bytecode Filtering
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Phase 6)
- **Context:** Phase 6 dry run on an isolated copy of PhantomLayer (`C:\Users\ADMIN\PhantomLayer_dryrun_copy`) revealed four engine issues:
  1. `PhantomLayer` uses a `src/` package layout (`src/phantomlayer/`), but tickets emit patches targeting module imports like `phantomlayer/sky/link_budget.py`. Without mapping, files were written outside `src/` and failed import during test execution.
  2. Running pytest inside the sandbox against `oracle/` generated Python bytecode cache files (`oracle/__pycache__/*.pyc`), which triggered a false `oracle_tamper` red-line violation during `Oracle.verify()`.
  3. `Checker.audit_oracle` audited all KAT files in the repository for every ticket (including unrelated KATs like `kat_r0_signal.json` from `R0-SIG`), causing disagreement errors on tickets that only addressed link budget power calculations.
  4. When a KAT fixture lacked a `"question"` field, `Checker.audit_oracle` threw `TypeError: argument of type 'NoneType' is not a container or iterable`.
- **Decision:**
  1. Enhanced `Repo.read`, `Repo.apply`, and `Sandbox.build` to detect `src/<package>` layouts and automatically resolve paths when `src/<package>` exists.
  2. Updated `Oracle.verify` to strictly ignore `__pycache__`, `*.pyc`, and `*.pyo` artifacts, preserving oracle integrity verification on actual source files.
  3. Scoped `Checker.audit_oracle` to inspect only the KAT fixtures relevant to the active ticket's requirements.
  4. Safeguarded KAT `"question"` lookups with `p.get("question") or ""` to avoid `NoneType` iterable errors.
  5. **Integrity Clarification:** The Phase 6 dry run was executed against the scripted mock backend (`demo/script.py`) with hardcoded responses, and is **NOT evidence that AEOLUS can build real tickets with a live LLM**. The hardcoded responses and unsourced values (such as NavIC -159.0 dBW) have been removed from `demo/script.py`, and building real tickets against PhantomLayer is officially classified as **unverified, needs live run**. Live repository `C:\Users\ADMIN\PhantomLayer` remained untouched.

## Decision 016: Ground-Truth Specification Citation Verification via `spec_cite.py`
- **Date:** 2026-11-18
- **Status:** Decided & Executed (Failure 2 Remediation)
- **Context:** Previous audit reports cited spec sections and page numbers from memory (e.g. claiming IRNSS 600 symbols was at Section 6.1 on Page 23, 2400 symbols at Section 6.2 on Page 25, 48 s on Page 25, GPS -158.5 dBW at Section 3.3.1.4, and LNAV 300 bits at Section 20.3.3.2). All five of these were factually wrong when checked against the ingested text.
- **Decision:** Created stdlib-only tool `scripts/spec_cite.py` to extract exact PDF page numbers (from `\x0c` form-feed characters), nearest preceding section headings, and 200-character context windows from ingested specs. Re-verified all five facts against ground truth:
  1. **IRNSS 25 bps data clock:** Page 22, Section 4.1.1 ("4.1.1 SPS Code Generation", Figure 7).
  2. **IRNSS subframe format & FEC:** Page 23, Section 5 ("5 IRNSS DATA STRUCTURE", 600 symbols at 50 sps) and Section 5.2 ("5.2 FEC ENCODING", rate 1/2 convolution encoded).
  3. **IRNSS master frame structure:** Page 25, Section 5.9 ("5.9 FRAME STRUCTURE", 2400 symbols long made of four 600-symbol subframes).
  4. **IRNSS 48 s broadcast interval:** Page 51, Section 6.3 ("6.3 BROADCAST INTERVALS", Table 31: Subframes 1 & 2 broadcast at least once every 48 seconds; 2400 symbols / 50 sps = 48 s).
  5. **GPS -158.5 dBW user-received signal level:** Table 3-Va (PDF page 35, Section 3.3.1.6 "User-Received Signal Levels", Satellite Blocks: Block IIR, IIR-M, IIF, GPS III, GPS IIIF, Channel L1, Signal C/A: -158.5 dBW; Channel L2, Signal L2C: -160.0 dBW for IIR-M/IIF and -158.5 dBW for GPS III/IIIF), Table 3-Vb (PDF page 36, Section 3.3.1.6 "User-Received Signal Levels", Satellite Blocks: GPS III and GPS IIIF, 30.69 MHz bandwidth, Channel L1, Signal C/A: -158.5 dBW; Channel L2, Signal L2C: -158.5 dBW), and Section 6.3.1 (PDF page 70, "Received Signals", Signal L1 C/A: -158.5 dBW into a 3 dBi linearly polarized antenna).
  6. **GPS LNAV subframe length & HOW:** Page 98, Section 20.3.1 (50 bps) and Section 20.3.2 (1500-bit frame of five 300-bit subframes); Page 110, Section 20.3.3.2 (HOW occurs every 6 seconds in the data frame).
  Added regression tests `test_spec_citations_in_docs_match_actual_spec_pages` and `test_old_hallucinated_citations_fail` in `tests/test_integrity.py`.

## Decision 017: Windows Git Hang Investigation & Concurrency Locks
- **Date:** 2026-11-19
- **Status:** Documented
- **Context:** Investigation of potential git hang issues on Windows during git worktree operations and pipeline execution.
- **Decision:** Windows git hang root cause: not established. Extra locks: not shown to be needed.
