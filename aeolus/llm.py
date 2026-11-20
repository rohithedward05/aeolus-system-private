"""LLM backends. Agents only see the LLM protocol: complete(role, system, user)."""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Protocol


class LLMError(Exception):
    pass


class LLMBusyError(LLMError):
    """Provider is overloaded or rate limited (429, 503, 529)."""
    def __init__(self, message: str, retries: int = 0):
        super().__init__(message)
        self.retries = retries


class LLMAuthError(LLMError):
    """API key rejected (401, 403, or 400 mentioning key)."""
    pass


class LLMModelError(LLMError):
    """Model name rejected by provider (404)."""
    pass


class LLMNetworkError(LLMError):
    """Network connection failure or timeout."""
    pass


@dataclass
class LLMResult:
    text: str
    tokens: int
    provider: str = ""
    model: str = ""


class LLM(Protocol):
    def complete(self, role: str, system: str, user: str) -> LLMResult: ...


def extract_json(text: str) -> dict:
    """Parse a JSON object from a model reply (plain, fenced, or embedded)."""
    text = text.strip()
    for cand in (text, *re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)):
        try:
            v = json.loads(cand)
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            pass
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            c = text[i]
            if in_str:
                esc = (c == "\\" and not esc)
                if c == '"' and not esc:
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        v = json.loads(text[start:i + 1])
                        if isinstance(v, dict):
                            return v
                    except json.JSONDecodeError:
                        pass
                    break
        start = text.find("{", start + 1)
    raise ValueError("no JSON object found in model reply")


def redact_secrets(text: str, keys: tuple[str, ...] = ()) -> str:
    """Scrub sensitive API keys from strings and exception messages."""
    if not isinstance(text, str):
        text = str(text)
    for k in keys:
        if k and len(k) > 4:
            text = text.replace(k, "[REDACTED_KEY]")
    text = re.sub(r"AIza[0-9A-Za-z-_]{35}", "[REDACTED_GEMINI_KEY]", text)
    text = re.sub(r"sk-[a-zA-Z0-9_-]{20,}", "[REDACTED_API_KEY]", text)
    text = re.sub(r"sk-ant-[a-zA-Z0-9_-]{20,}", "[REDACTED_ANTHROPIC_KEY]", text)
    return text


def parse_retry_after(headers, default: float) -> float:
    """Parse Retry-After header safely on 429 rate limit responses."""
    if not headers:
        return default
    ra = headers.get("Retry-After")
    if not ra:
        return default
    try:
        val = float(ra)
        return min(max(val, 0.5), 120.0)
    except ValueError:
        return default


HARD_ROLES = {"spec_analyst", "architect", "debugger"}


def classify_http_error(code: int, body: str, api_key: str = "") -> None:
    """Raises specific LLMError subclasses for non-retryable classified HTTP errors."""
    redacted_body = redact_secrets(body, (api_key,) if api_key else ())
    if code == 404:
        raise LLMModelError(f"model name rejected by provider: set AEOLUS_MODEL (HTTP 404: {redacted_body})")
    if code in (401, 403) or (code == 400 and ("key" in redacted_body.lower() or "credential" in redacted_body.lower() or "api_key" in redacted_body.lower())):
        raise LLMAuthError(f"API key rejected: check the key (HTTP {code}: {redacted_body})")


def raise_exhausted_error(last_code: int | str | None, last_error: str, retries: int, api_key: str = "") -> None:
    """Raises classified error after retry attempts are exhausted."""
    if last_code in (429, 503, 529):
        raise LLMBusyError(f"provider busy or rate-limited, NOT a config error. Wait and retry. Retries used: {retries}", retries=retries)
    if last_code == "network":
        raise LLMNetworkError(f"network problem: {last_error}")
    raise LLMError(redact_secrets(f"LLM unavailable after {retries} attempts: {last_error}", (api_key,) if api_key else ()))


class AnthropicLLM:
    """Anthropic Messages API over urllib (no third-party dependency)."""

    def __init__(self, model: str | None = None, model_hard: str | None = None,
                 api_key: str | None = None, base_url: str = "https://api.anthropic.com",
                 max_tokens: int = 8000, timeout: float = 180.0, retries: int = 4,
                 max_wait: float | None = None,
                 sleep: Callable = time.sleep, opener: Callable | None = None):
        raw_model = model if model is not None else os.environ.get("AEOLUS_MODEL")
        if not raw_model or not str(raw_model).strip():
            raw_model = "claude-sonnet-5-5"
            sys.stderr.write(
                "[WARNING: UNVERIFIED MODEL] No model explicitly configured for Anthropic. "
                "Using fallback 'claude-sonnet-5-5' (confirmed by founder, not fetched from provider docs). "
                "Set AEOLUS_MODEL to an authoritative model ID.\n"
            )
        self.model = raw_model.strip()
        raw_hard = model_hard if model_hard is not None else os.environ.get("AEOLUS_MODEL_HARD", self.model)
        self.model_hard = raw_hard.strip() if raw_hard and str(raw_hard).strip() else self.model
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self.base_url, self.max_tokens = base_url.rstrip("/"), max_tokens
        self.timeout, self.retries, self.max_wait, self.sleep = float(timeout), int(retries), max_wait, sleep
        self.opener = opener
        self.last_retries_used: int = 0
        self.last_time_waiting: float = 0.0
        if not self.api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set")

    def complete(self, role: str, system: str, user: str) -> LLMResult:
        chosen_model = self.model_hard if role in HARD_ROLES else self.model
        body = json.dumps({
            "model": chosen_model,
            "max_tokens": self.max_tokens, "system": system,
            "messages": [{"role": "user", "content": user}]}).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + "/v1/messages", data=body, method="POST",
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                     "content-type": "application/json"})
        last = None
        last_code = None
        open_fn = self.opener or urllib.request.urlopen
        t_start = time.monotonic()
        overall_limit = float(self.max_wait if self.max_wait is not None else self.timeout)
        deadline = t_start + overall_limit
        self.last_retries_used = 0
        self.last_time_waiting = 0.0

        for attempt in range(self.retries):
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                elapsed = time.monotonic() - t_start
                raise LLMBusyError(
                    f"provider busy or rate-limited, NOT a config error. Wall-clock deadline of {overall_limit:.1f}s exceeded after {self.last_retries_used} retries (waited {self.last_time_waiting:.1f}s, elapsed {elapsed:.2f}s). Last error: {last}",
                    retries=self.last_retries_used
                )
            req_timeout = min(self.timeout, remaining)
            try:
                with open_fn(req, timeout=req_timeout) as r:
                    data = json.loads(r.read())
                stop_reason = data.get("stop_reason")
                if stop_reason == "max_tokens":
                    raise LLMError("Anthropic output truncated: max_tokens reached")
                text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
                if not text and not data.get("content"):
                    raise LLMError("Anthropic returned empty content")
                u = data.get("usage", {})
                return LLMResult(text, int(u.get("input_tokens", 0)) + int(u.get("output_tokens", 0)),
                                 provider="anthropic", model=chosen_model)
            except urllib.error.HTTPError as e:
                self.last_retries_used += 1
                redacted_body = redact_secrets(e.read()[:300].decode("utf-8", errors="replace"), (self.api_key,))
                last_code = e.code
                last = f"HTTP {e.code}: {redacted_body}"
                classify_http_error(e.code, redacted_body, self.api_key)
                if e.code not in (408, 409, 429, 500, 502, 503, 529):
                    raise LLMError(redact_secrets(last, (self.api_key,)))
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    elapsed = time.monotonic() - t_start
                    raise LLMBusyError(
                        f"provider busy or rate-limited, NOT a config error. Wall-clock deadline of {overall_limit:.1f}s exceeded after {self.last_retries_used} retries (waited {self.last_time_waiting:.1f}s, elapsed {elapsed:.2f}s). Last error: {last}",
                        retries=self.last_retries_used
                    )
                nominal_wait = parse_retry_after(e.headers, min(2 ** attempt, 30))
                capped_wait = min(float(nominal_wait), remaining)
                self.sleep(capped_wait)
                self.last_time_waiting += capped_wait
                continue
            except (urllib.error.URLError, TimeoutError) as e:
                self.last_retries_used += 1
                last_code = "network"
                last = redact_secrets(str(e), (self.api_key,))
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    elapsed = time.monotonic() - t_start
                    raise LLMBusyError(
                        f"provider busy or rate-limited, NOT a config error. Wall-clock deadline of {overall_limit:.1f}s exceeded after {self.last_retries_used} retries (waited {self.last_time_waiting:.1f}s, elapsed {elapsed:.2f}s). Last error: {last}",
                        retries=self.last_retries_used
                    )
                nominal_wait = min(2 ** attempt, 30)
                capped_wait = min(float(nominal_wait), remaining)
                self.sleep(capped_wait)
                self.last_time_waiting += capped_wait
        raise_exhausted_error(last_code, last or "", self.last_retries_used, self.api_key)


class GeminiLLM:
    """Google Gemini API over urllib."""

    def __init__(self, model: str | None = None, model_hard: str | None = None,
                 api_key: str | None = None, base_url: str = "https://generativelanguage.googleapis.com",
                 max_tokens: int = 8000, timeout: float = 180.0, retries: int = 4,
                 max_wait: float | None = None,
                 sleep: Callable = time.sleep, opener: Callable | None = None,
                 thinking_budget: int = 1024):
        raw_model = model if model is not None else os.environ.get("AEOLUS_MODEL")
        if not raw_model or not str(raw_model).strip():
            raise LLMError("No model configured for Gemini. Set AEOLUS_MODEL environment variable or pass --model.")
        self.model = raw_model.strip()
        raw_hard = model_hard if model_hard is not None else os.environ.get("AEOLUS_MODEL_HARD", self.model)
        self.model_hard = raw_hard.strip() if raw_hard and str(raw_hard).strip() else self.model
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY", "")
        self.base_url = base_url.rstrip("/")
        self.max_tokens = max_tokens
        self.timeout, self.retries, self.max_wait, self.sleep = float(timeout), int(retries), max_wait, sleep
        self.opener = opener
        self.thinking_budget = thinking_budget
        self.last_retries_used: int = 0
        self.last_time_waiting: float = 0.0
        if not self.api_key:
            raise LLMError("GEMINI_API_KEY or GOOGLE_API_KEY is not set")

    def complete(self, role: str, system: str, user: str) -> LLMResult:
        chosen_model = self.model_hard if role in HARD_ROLES else self.model
        url = f"{self.base_url}/v1beta/models/{chosen_model}:generateContent"
        gen_cfg = {
            "responseMimeType": "application/json",
            "temperature": 0.2,
            "maxOutputTokens": self.max_tokens
        }
        if self.thinking_budget is not None:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": self.thinking_budget}

        body = json.dumps({
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": gen_cfg
        }).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": self.api_key}
        )
        open_fn = self.opener or urllib.request.urlopen
        last = None
        last_code = None
        t_start = time.monotonic()
        overall_limit = float(self.max_wait if self.max_wait is not None else self.timeout)
        deadline = t_start + overall_limit
        self.last_retries_used = 0
        self.last_time_waiting = 0.0

        for attempt in range(self.retries):
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                elapsed = time.monotonic() - t_start
                raise LLMBusyError(
                    f"provider busy or rate-limited, NOT a config error. Wall-clock deadline of {overall_limit:.1f}s exceeded after {self.last_retries_used} retries (waited {self.last_time_waiting:.1f}s, elapsed {elapsed:.2f}s). Last error: {last}",
                    retries=self.last_retries_used
                )
            req_timeout = min(self.timeout, remaining)
            try:
                with open_fn(req, timeout=req_timeout) as r:
                    data = json.loads(r.read())
                cands = data.get("candidates", [])
                if not cands:
                    raise LLMError("Gemini returned empty candidates")
                cand = cands[0]
                finish_reason = cand.get("finishReason", "")
                if finish_reason in ("MAX_TOKENS", "LENGTH"):
                    raise LLMError("Gemini output truncated: MAX_TOKENS reached")
                if finish_reason in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"):
                    raise LLMError(f"Gemini output blocked by safety policy: {finish_reason}")
                parts = cand.get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts)
                tokens = int(data.get("usageMetadata", {}).get("totalTokenCount", 0))
                return LLMResult(text, tokens, provider="gemini", model=chosen_model)
            except urllib.error.HTTPError as e:
                self.last_retries_used += 1
                redacted_body = redact_secrets(e.read()[:300].decode("utf-8", errors="replace"), (self.api_key,))
                last_code = e.code
                last = f"HTTP {e.code}: {redacted_body}"
                classify_http_error(e.code, redacted_body, self.api_key)
                if e.code not in (408, 409, 429, 500, 502, 503, 529):
                    raise LLMError(redact_secrets(last, (self.api_key,)))
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    elapsed = time.monotonic() - t_start
                    raise LLMBusyError(
                        f"provider busy or rate-limited, NOT a config error. Wall-clock deadline of {overall_limit:.1f}s exceeded after {self.last_retries_used} retries (waited {self.last_time_waiting:.1f}s, elapsed {elapsed:.2f}s). Last error: {last}",
                        retries=self.last_retries_used
                    )
                nominal_wait = parse_retry_after(e.headers, min(2 ** attempt, 30))
                capped_wait = min(float(nominal_wait), remaining)
                self.sleep(capped_wait)
                self.last_time_waiting += capped_wait
                continue
            except (urllib.error.URLError, TimeoutError) as e:
                self.last_retries_used += 1
                last_code = "network"
                last = redact_secrets(str(e), (self.api_key,))
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    elapsed = time.monotonic() - t_start
                    raise LLMBusyError(
                        f"provider busy or rate-limited, NOT a config error. Wall-clock deadline of {overall_limit:.1f}s exceeded after {self.last_retries_used} retries (waited {self.last_time_waiting:.1f}s, elapsed {elapsed:.2f}s). Last error: {last}",
                        retries=self.last_retries_used
                    )
                nominal_wait = min(2 ** attempt, 30)
                capped_wait = min(float(nominal_wait), remaining)
                self.sleep(capped_wait)
                self.last_time_waiting += capped_wait
        raise_exhausted_error(last_code, last or "", self.last_retries_used, self.api_key)


class OpenAILLM:
    """OpenAI-compatible Messages API (OpenAI, DeepSeek, Ollama, LocalAI) over urllib."""

    def __init__(self, model: str | None = None, model_hard: str | None = None,
                 api_key: str | None = None, base_url: str | None = None,
                 max_tokens: int = 8000, timeout: float = 180.0, retries: int = 4,
                 max_wait: float | None = None,
                 sleep: Callable = time.sleep, opener: Callable | None = None):
        raw_model = model if model is not None else os.environ.get("AEOLUS_MODEL")
        if not raw_model or not str(raw_model).strip():
            raise LLMError("No model configured for OpenAI. Set AEOLUS_MODEL environment variable or pass --model.")
        self.model = raw_model.strip()
        raw_hard = model_hard if model_hard is not None else os.environ.get("AEOLUS_MODEL_HARD", self.model)
        self.model_hard = raw_hard.strip() if raw_hard and str(raw_hard).strip() else self.model
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.max_tokens = max_tokens
        self.timeout, self.retries, self.max_wait, self.sleep = float(timeout), int(retries), max_wait, sleep
        self.opener = opener
        self.last_retries_used: int = 0
        self.last_time_waiting: float = 0.0
        if not self.api_key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            raise LLMError("OPENAI_API_KEY is not set")

    def complete(self, role: str, system: str, user: str) -> LLMResult:
        chosen_model = self.model_hard if role in HARD_ROLES else self.model
        url = f"{self.base_url}/chat/completions"
        body = json.dumps({
            "model": chosen_model,
            "max_tokens": self.max_tokens,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user}
            ]
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(url, data=body, method="POST", headers=headers)
        open_fn = self.opener or urllib.request.urlopen
        last = None
        last_code = None
        t_start = time.monotonic()
        overall_limit = float(self.max_wait if self.max_wait is not None else self.timeout)
        deadline = t_start + overall_limit
        self.last_retries_used = 0
        self.last_time_waiting = 0.0

        for attempt in range(self.retries):
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                elapsed = time.monotonic() - t_start
                raise LLMBusyError(
                    f"provider busy or rate-limited, NOT a config error. Wall-clock deadline of {overall_limit:.1f}s exceeded after {self.last_retries_used} retries (waited {self.last_time_waiting:.1f}s, elapsed {elapsed:.2f}s). Last error: {last}",
                    retries=self.last_retries_used
                )
            req_timeout = min(self.timeout, remaining)
            try:
                with open_fn(req, timeout=req_timeout) as r:
                    data = json.loads(r.read())
                choices = data.get("choices", [])
                if not choices:
                    raise LLMError("OpenAI returned empty choices")
                choice = choices[0]
                finish_reason = choice.get("finish_reason")
                if finish_reason == "length":
                    raise LLMError("OpenAI output truncated: max_tokens length reached")
                if finish_reason == "content_filter":
                    raise LLMError("OpenAI output blocked by content filter")
                text = choice.get("message", {}).get("content", "")
                tokens = int(data.get("usage", {}).get("total_tokens", 0))
                return LLMResult(text, tokens, provider="openai", model=chosen_model)
            except urllib.error.HTTPError as e:
                self.last_retries_used += 1
                redacted_body = redact_secrets(e.read()[:300].decode("utf-8", errors="replace"), (self.api_key,))
                last_code = e.code
                last = f"HTTP {e.code}: {redacted_body}"
                classify_http_error(e.code, redacted_body, self.api_key)
                if e.code not in (408, 409, 429, 500, 502, 503, 529):
                    raise LLMError(redact_secrets(last, (self.api_key,)))
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    elapsed = time.monotonic() - t_start
                    raise LLMBusyError(
                        f"provider busy or rate-limited, NOT a config error. Wall-clock deadline of {overall_limit:.1f}s exceeded after {self.last_retries_used} retries (waited {self.last_time_waiting:.1f}s, elapsed {elapsed:.2f}s). Last error: {last}",
                        retries=self.last_retries_used
                    )
                nominal_wait = parse_retry_after(e.headers, min(2 ** attempt, 30))
                capped_wait = min(float(nominal_wait), remaining)
                self.sleep(capped_wait)
                self.last_time_waiting += capped_wait
                continue
            except (urllib.error.URLError, TimeoutError) as e:
                self.last_retries_used += 1
                last_code = "network"
                last = redact_secrets(str(e), (self.api_key,))
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    elapsed = time.monotonic() - t_start
                    raise LLMBusyError(
                        f"provider busy or rate-limited, NOT a config error. Wall-clock deadline of {overall_limit:.1f}s exceeded after {self.last_retries_used} retries (waited {self.last_time_waiting:.1f}s, elapsed {elapsed:.2f}s). Last error: {last}",
                        retries=self.last_retries_used
                    )
                nominal_wait = min(2 ** attempt, 30)
                capped_wait = min(float(nominal_wait), remaining)
                self.sleep(capped_wait)
                self.last_time_waiting += capped_wait
        raise_exhausted_error(last_code, last or "", self.last_retries_used, self.api_key)


class ScriptedLLM:
    """Deterministic offline backend: handlers[role](system, payload) -> dict."""

    def __init__(self, handlers: dict[str, Callable[[str, dict], dict]]):
        self.handlers = handlers
        self.calls: list[tuple[str, str]] = []

    def complete(self, role: str, system: str, user: str) -> LLMResult:
        payload = json.loads(user)
        self.calls.append((role, payload.get("ticket")))
        if role not in self.handlers:
            raise LLMError(f"no scripted handler for role '{role}'")
        text = json.dumps(self.handlers[role](system, payload))
        return LLMResult(text, (len(system) + len(user) + len(text)) // 4, provider="scripted", model="scripted")


class RouterLLM:
    """Routes completion requests per role to specific LLM provider/model instances."""

    def __init__(self, routes: dict[str, LLM], default: LLM):
        self.routes = routes
        self.default = default

    def get_role_client(self, role: str) -> LLM:
        return self.routes.get(role, self.default)

    def complete(self, role: str, system: str, user: str) -> LLMResult:
        client = self.get_role_client(role)
        return client.complete(role, system, user)


def _build_single_backend(spec: str, fallback_hard: str | None = None) -> LLM:
    """Builds a single LLM backend from a provider or provider:model specification."""
    parts = spec.split(":", 1)
    provider = parts[0].strip().lower()
    model = parts[1].strip() if len(parts) > 1 else None

    if provider == "gemini":
        return GeminiLLM(model=model, model_hard=fallback_hard or model)
    elif provider == "anthropic":
        return AnthropicLLM(model=model, model_hard=fallback_hard or model)
    elif provider == "openai":
        return OpenAILLM(model=model, model_hard=fallback_hard or model)
    elif provider in ("scripted", "mock"):
        from .demo.script import build_llm
        return build_llm()
    else:
        raise LLMError(f"unknown LLM provider '{provider}' in routing spec '{spec}'")


def create_llm(cfg=None, backend: str | None = None, model: str | None = None, model_hard: str | None = None,
               timeout: float | None = None, retries: int | None = None, max_wait: float | None = None, **kwargs) -> LLM:
    """Factory to create an LLM client with auto-detection of provider and per-role routing."""
    chosen_backend = backend or (getattr(cfg, "backend", None) if cfg else None) or "auto"
    chosen_model = model or (getattr(cfg, "model", None) if cfg else None)
    chosen_model_hard = model_hard or (getattr(cfg, "model_hard", None) if cfg else None)

    eff_timeout = timeout or getattr(cfg, "step_timeout_s", 180.0)
    eff_retries = retries if retries is not None else getattr(cfg, "max_failures", 4)
    eff_max_wait = max_wait or getattr(cfg, "ticket_wall_s", None)
    common_kw = {"timeout": eff_timeout, "retries": eff_retries, "max_wait": eff_max_wait}
    for k in ("opener", "sleep"):
        if k in kwargs:
            common_kw[k] = kwargs[k]

    if chosen_backend == "auto":
        if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            chosen_backend = "gemini"
        elif os.environ.get("ANTHROPIC_API_KEY"):
            chosen_backend = "anthropic"
        elif os.environ.get("OPENAI_API_KEY"):
            chosen_backend = "openai"
        else:
            chosen_backend = "scripted"

    if chosen_backend == "gemini":
        default_client = GeminiLLM(model=chosen_model,
                                   model_hard=chosen_model_hard or chosen_model,
                                   **common_kw)
    elif chosen_backend == "anthropic":
        default_client = AnthropicLLM(model=chosen_model,
                                      model_hard=chosen_model_hard or chosen_model,
                                      **common_kw)
    elif chosen_backend == "openai":
        default_client = OpenAILLM(model=chosen_model,
                                   model_hard=chosen_model_hard or chosen_model,
                                   **common_kw)
    elif chosen_backend in ("scripted", "mock"):
        from .demo.script import build_llm
        default_client = build_llm()
    else:
        raise LLMError(f"unknown LLM backend '{chosen_backend}'")

    role_models = getattr(cfg, "role_models", None)
    if role_models and isinstance(role_models, dict):
        routes = {}
        for r_name, r_spec in role_models.items():
            routes[r_name] = _build_single_backend(r_spec, fallback_hard=chosen_model_hard)
        return RouterLLM(routes, default=default_client)

    return default_client
