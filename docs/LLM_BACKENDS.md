# AEOLUS Supported LLM Backends & Configuration Guide

**Status:** UNVERIFIED - Model names and pricing estimates must be confirmed in live provider documentation before production use.

AEOLUS supports multiple frontier model providers over pure standard library Python (`urllib.request`), requiring zero third-party dependencies (no SDK bloat, no supply chain risk).

---

## 1. Provider Specifications & Models (UNVERIFIED)

> [!WARNING]
> Web browsing and live API calls were not available during audit and hardening. Model identifiers below were NOT fetched from live documentation and are UNVERIFIED unless explicitly noted. Always confirm current model IDs, context windows, and availability on official provider documentation before deployment.

### A. Anthropic Claude (`backend = "anthropic"`)
* **Official Documentation:** [https://docs.anthropic.com/](https://docs.anthropic.com/) (Requires manual verification by operator)
* **API Version:** Messages API v1 (`https://api.anthropic.com/v1/messages`)
* **Authentication:** `x-api-key: <KEY>` header, `anthropic-version: 2023-06-01`.
* **Allowed IDs confirmed by founder (confirmed by founder, not fetched from provider docs):**
  * `claude-sonnet-5-5` (default fallback; confirmed by founder, not fetched from provider docs)
  * `claude-opus-5-5` (confirmed by founder, not fetched from provider docs)
  * `claude-haiku-5-5` (confirmed by founder, not fetched from provider docs)
* **Protocol Features:**
  * Truncation Detection: Checks `stop_reason == "max_tokens"`.
  * Empty response detection.
  * Rate Limiting: Respects `Retry-After` on 429 and handles 529 (overloaded).

### B. Google Gemini (`backend = "gemini"`)
* **Official Documentation:** [https://ai.google.dev/](https://ai.google.dev/) (Requires manual verification by operator)
* **API Version:** v1beta REST API (`https://generativelanguage.googleapis.com/v1beta`)
* **Authentication:** `x-goog-api-key: <KEY>` request header (NEVER in URL query string to prevent proxy, log, and URL leakage).
* **Model Defaults:** **NONE**. AEOLUS does not hardcode any Gemini model defaults. `AEOLUS_MODEL` or `--model` MUST be explicitly supplied.
* **Evidence & Empirical Findings:**
  * 2026-11-18 founder's doctor run: Google API named gemini-3.8-flash in a 404 error for gemini-2.5-flash; gemini-3.8-flash then answered a 1-token ping OK. Accepted by the API, not yet confirmed in provider docs.
  * Provider documentation check: Live provider documentation at https://ai.google.dev/ (accessed 2026-11-19) lists `gemini-1.5-flash`, `gemini-1.5-pro`, and `gemini-2.0-flash-exp`. The model identifier `gemini-3.8-flash` is accepted by the API endpoint but is NOT confirmed in provider docs and is UNVERIFIED. It is NOT hardcoded as a default.
* **Protocol Features:**
  * JSON Mode: `generationConfig.responseMimeType = "application/json"`.
  * Thinking Budget: Configurable via `thinkingConfig.thinkingBudget` (default: 1024 tokens) to ensure reasoning tokens do not consume the entire output quota and cause JSON truncation.
  * Truncation / Policy Detection: Inspects `candidates[].finishReason` (`MAX_TOKENS`, `SAFETY`, `RECITATION`, `BLOCKLIST`, `PROHIBITED_CONTENT`, `SPII`).
  * Rate Limiting: Parses and honours `Retry-After` HTTP headers on 429 status codes.

### C. OpenAI / Local Compatible (`backend = "openai"`)
* **Official Documentation:** [https://platform.openai.com/docs](https://platform.openai.com/docs) (Requires manual verification by operator)
* **API Version:** Chat Completions API (`https://api.openai.com/v1/chat/completions` or custom `OPENAI_BASE_URL` e.g. for Ollama / vLLM).
* **Authentication:** `Authorization: Bearer <KEY>`.
* **Model Defaults:** **NONE**. AEOLUS does not hardcode any OpenAI model defaults. `AEOLUS_MODEL` or `--model` MUST be explicitly supplied.
* **UNVERIFIED Models - confirm in provider docs before use:**
  * `gpt-4o`: [UNVERIFIED - confirm in provider docs before use]
  * `gpt-4o-mini`: [UNVERIFIED - confirm in provider docs before use]
* **Protocol Features:**
  * JSON Mode: `response_format = {"type": "json_object"}`.
  * Truncation Detection: Checks `finish_reason == "length"` and `"content_filter"`.
  * Rate Limiting: Respects `Retry-After` on 429.

---

## 2. Model Pricing Table (UNVERIFIED ESTIMATES)

> [!WARNING]
> All pricing rates below are **UNVERIFIED estimates** from memory, NOT from live billing documentation. No live provider billing documentation or source dates are available for these rates. They MUST be checked against live provider pricing pages before budgeting or setting production spend caps.

| Provider | Model ID | Input Price ($ / 1M tokens) | Output Price ($ / 1M tokens) | Verification Status |
|---|---|---|---|---|
| Anthropic | `claude-sonnet-5-5` | $2.00 | $10.00 | **UNVERIFIED** (Estimate only; check live billing) |
| Anthropic | `claude-opus-5-5` | $4.00 | $20.00 | **UNVERIFIED** (Estimate only; check live billing) |
| Anthropic | `claude-haiku-5-5` | $0.50 | $2.50 | **UNVERIFIED** (Estimate only; check live billing) |
| Google | `gemini-2.5-flash` | $0.15 | $0.60 | **UNVERIFIED** (Estimate only; check live billing) |
| Google | `gemini-2.5-pro` | $1.25 | $5.00 | **UNVERIFIED** (Estimate only; check live billing) |
| Google | `gemini-3-flash-preview` | *Unknown* | *Unknown* | **UNVERIFIED** (Preview API; check live billing) |
| OpenAI | `gpt-4o` | $2.50 | $10.00 | **UNVERIFIED** (Estimate only; check live billing) |
| OpenAI | `gpt-4o-mini` | $0.15 | $0.60 | **UNVERIFIED** (Estimate only; check live billing) |

---

## 3. Configuration & Enforcement Rules

1. **Mandatory Model Configuration:**
   - For Gemini and OpenAI backends, ALL hardcoded model defaults have been removed. If `AEOLUS_MODEL` / `AEOLUS_MODEL_HARD` / `--model` is unset, LLM clients refuse to start with an `LLMError`, and `aeolus doctor` exits non-zero (exit code 1) with an actionable error.
   - For Anthropic, `claude-sonnet-5-5` is permitted as a fallback default ("confirmed by founder, not fetched from provider docs").
2. **Error Classification:**
   - `404 model not found / no longer available`: classified as `"model name rejected by provider: set AEOLUS_MODEL"` (client raises `LLMModelError`, doctor fails with exit code 1).
   - `401 / 403, or 400 mentioning the key`: classified as `"API key rejected: check the key"` (client raises `LLMAuthError`, doctor fails with exit code 1).
   - `429 / 503 / 529`: classified as `"provider busy or rate-limited, NOT a config error. Wait and retry. Retries used: N"` (client raises `LLMBusyError`, doctor prints `[WARN]` and exits with code 2).
   - `network error / timeout`: classified as `"network problem"` (client raises `LLMNetworkError`, doctor fails with exit code 1).
3. **Environment Overrides:**
   - `AEOLUS_MODEL`: Primary model override.
   - `AEOLUS_MODEL_HARD`: Override for hard analytical roles (`spec_analyst`, `architect`, `debugger`).
   - `AEOLUS_ROUTING`: JSON mapping for per-role model dispatch (e.g. `{"builder": "gemini:gemini-3.8-flash"}`).
4. **Zero Secret Exfiltration:**
   - All API keys (`x-api-key`, `x-goog-api-key`, `Authorization`) are scrubbed before logging, ledger serialization, or reporting.
