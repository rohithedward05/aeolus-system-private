# AEOLUS Multi-Agent Organisation & Governance Plan (AEOLUS_Org_Plan.md)

**System:** AEOLUS Autonomous Build System  
**Target Repository:** PhantomLayer Research GNSS Simulator  
**Governing Charter:** Ambastion Research Charter  
**Status:** Reconciled with Codebase (Phase 5)

---

## 1. Governance Principles & Charter Red Lines

The Ambastion Research Charter establishes immutable boundaries that no autonomous agent or pipeline is permitted to bypass. Any violation halts the pipeline immediately and escalates to the founder:
1. **Zero RF Transmission:** Software simulates signals into files or memory streams; it never connects to or drives RF transmitter hardware.
2. **Offline & Air-Gapped Operation:** Zero external telemetry, tracking, or cloud calls. Python core is 100% standard library; UI is served locally without CDNs.
3. **Deception Boundary:** Signal deception and spoofing profiles are restricted strictly to fixed library profiles with defined attenuation levels. Adaptive or autonomous attacking models are strictly prohibited.
4. **Licensing Isolation:** Zero GPL code is linked into the core engine. LGPL components are permitted solely as dynamic, unmodified libraries.
5. **Specification Fidelity:** Agents implement only what public specifications (IS-GPS-200N, ISRO IRNSS SPS ICD, SigMF, VITA 49) define. If a spec is silent, a `spec_gap` is recorded; agents never guess.
6. **Immutable Cryptographic Integrity:** All operations are recorded in a SHA256 hash-chained ledger. The oracle test suite is sealed. Release candidate signing requires offline founder Ed25519 keys (never sign in UI).

---

## 2. Multi-Agent Roster: Roles, Authority Limits & Review Gates

| Agent Name | Role Class | Authority Limits | Inputs / Artifacts | Review & Escalation Gates | Immutable / Tunable | Code Implementation |
|---|---|---|---|---|---|---|
| **Marshal** | Orchestrator | Orders tickets, selects concurrency (1..8), syncs founder queue decisions, triggers release candidates. Never writes code or judges correctness. | `roadmap.json`, `tickets.json`, Founder Queue | Stalls / budget exhaustions halted by Watchdog; human tasks routed to Founder Inbox. | Immutable | `aeolus/marshal.py` |
| **Spec Analyst** | Specification & KAT Derivation | Ingests real specification PDFs (`specs/IS-GPS-200N.txt`, `IRNSS-SPS-ICD.txt`). Derives requirements (`REQ-...`) and KAT oracle tests. Must cite spec page and section. | Spec text, ICD anchors | Exact test name matching enforced; re-asks model once on bad names; parks as `spec_missing` if spec < 20 KB. | Tunable (V0+) | `aeolus/agents/spec_analyst.py`, `aeolus/specs.py` |
| **Architect** | Boundaries & Contracts | Defines module interfaces (`contracts/`), process skeletons, and task breakdowns. Enforces GPL/LGPL isolation boundaries. | Derived requirements, existing modules | Breaking API changes or schema modifications require Founder approval (`breaks_decided`). | Tunable (V0+) | `aeolus/agents/architect.py` |
| **Builder** | Implementation Specialist | Implements code in target repository (`phantomlayer/`). Cannot modify oracle tests, lower tolerances, or add dependencies. Uses search/replace diff edits. | Architectural contract, repo snapshot | Failure routes to Debugger; max 3 attempts on retry ladder. | Tunable (V0+) | `aeolus/agents/builder.py`, `aeolus/diffs.py` |
| **Checker** | Independent Verification | Independently derives KAT answers from spec text alone. Executes test suite with 2 distinct hash seeds for determinism. | Specification excerpts, built modules | Independent Model Gate: Warns loudly if Checker shares provider/model with Spec Analyst. | Immutable | `aeolus/agents/checker.py` |
| **Red-Line Guardian** | Constitutional Gatekeeper | Verifies compliance against Charter red lines and secret leakage rules. Inspects patches for secrets and API keys. | File patches, diffs, module imports | Absolute veto power: any violation immediately parks ticket as `redline` for Founder review. | Immutable | `aeolus/agents/guardian.py`, `aeolus/guards.py` |
| **Reviewer** | Quality & License Audit | Audits code quality, clean architecture, licensing boundaries, and compiled-core friendliness. | Builder patch, test output | Rejects non-conforming patches; comments logged to ledger. | Tunable (V0+) | `aeolus/agents/reviewer.py` |
| **Performance Eng.** | Margin & Optimization | Measures real-time execution margin (target >= 1.5x on benchmark). Selects optimization strategies. | Benchmarks (`bench/realtime_margin.py`) | Fails build if margin < 1.5x; escalates spend/hardware requirements to Founder. | Tunable (V0+) | `aeolus/agents/performance.py` |
| **Debugger & Triage** | Diagnosis & Routing | Investigates failures, identifies root causes, tags failure classes, chooses recovery route (`builder`, `spec`, `split`, `escalate`). | Test failure outputs, traceback, diffs | Formulates structured diagnosis displayed in Ticket Drawer and Founder Inbox. | Tunable (V0+) | `aeolus/agents/debugger.py` |
| **Release & Evidence** | Candidate Generation | Deterministically bundles candidate release: exit test verification, evidence completeness, ledger head, oracle manifest hash. | Merged tickets, exit gate test results | Never signs in UI. Emits instructions for offline Ed25519 founder signature. | Immutable | `aeolus/agents/release.py` |
| **Retrospective** | Autonomous Learning | Formulates learned rules from recurring failures. Runs candidate rules through Replay Benchmark before promotion. | Debugger lessons, historical test replay | Promotion Gate: Only rules that prevent regression without breaking existing passing tests advance to V1, V2. | Immutable | `aeolus/agents/retro.py`, `aeolus/playbook.py` |
| **Watchdog** | Deadlock & Spend Guard | Monitors execution timeouts (wall-clock stalls) and per-ticket token budgets. | Active threads, budget timers, CostTracker | Emergency Kill Switch: immediately halts pipeline if per-run ($25) or per-day ($100) currency cap exceeded. | Immutable | `aeolus/agents/watchdog.py`, `aeolus/cost.py` |

---

## 3. Reconciled Differences & Codebase Alignment

1. **Agent Authority Boundaries:**
   - *Audit finding:* Earlier code permitted `SpecAnalyst` to silently remap test names, blurring the authority boundary between Spec Analyst and Builder.
   - *Reconciliation:* Reverted silent remapping; Spec Analyst is now strictly constrained to exact test names matching oracle KAT fixtures.
2. **Review Gates & Retries:**
   - *Audit finding:* Agent errors in Spec and Architect stages formerly bypassed retry loops and parked as unhandled exceptions.
   - *Reconciliation:* Integrated two-stage feedback retry loops with corrective error prompting before escalating to Founder Inbox.
3. **Model Independence Gate:**
   - *Audit finding:* Spec Analyst and Checker could silently run on the same LLM backend, defeating the constitutional independence principle.
   - *Reconciliation:* Implemented `RouterLLM` and added an explicit audit check in `Checker.audit_oracle` and `/api/settings` that issues loud warnings if models match.
4. **Release Signing Gate:**
   - *Audit finding:* Potential ambiguity regarding whether release candidates could be signed via the web UI.
   - *Reconciliation:* Explicitly established policy and UI banners prohibiting web UI signing. Added offline CLI command instructions (`aeolus release sign <ID> --key <KEY>`).
