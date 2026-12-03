"""Zero-cost & multi-provider AI Copilot engine grounded in QNX 8.0 rules.

Supports 4 providers with smart Auto model discovery and automatic free-tier fallback:
  - "none"   : Zero-Key local rule-based QNX 8.0 analyzer & template advisor
  - "gemini" : Google Gemini REST API (live discovery + Auto fallback or custom model ID)
  - "groq"   : Groq OpenAI-compatible REST API (live discovery + Auto fallback or custom model ID)
  - "ollama" : Local Ollama REST API (http://localhost:11434)
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

import httpx

from .config import RULES_FILE, AppSettings


# HTTP statuses that trigger Circuit Breaker cooldown + automatic fallback
FALLBACK_HTTP_STATUSES = {403, 404, 429, 500, 502, 503, 504}
MAX_FALLBACK_ATTEMPTS = 4
MODEL_COOLDOWN_SECONDS = 300.0  # 5 minutes

# Strict per-model HTTP timeouts (6s) for fast same-request failover
AI_REQUEST_TIMEOUT = httpx.Timeout(6.0, connect=4.0)
AI_DISCOVERY_TIMEOUT = httpx.Timeout(6.0, connect=4.0)
OLLAMA_REQUEST_TIMEOUT = httpx.Timeout(12.0, connect=4.0)

# In-memory Circuit Breaker: model_id -> expiry monotonic timestamp
model_cooldowns: dict[str, float] = {}

# Session-scoped caches
_resolved_model_cache: dict[tuple[str, str], str] = {}
_discovery_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
DISCOVERY_CACHE_TTL_SECONDS = 300.0

CLOUD_SATURATED_NOTICE = (
    "Cloud models temporarily saturated — resolved via Local Fallback Engine"
)

GEMINI_EXCLUDED_SUBSTRINGS = (
    "embed",
    "imagen",
    "veo",
    "audio",
    "tts",
    "live",
    "vision",
    "aqa",
    "bison",
    "gecko",
    "robotics",
    "computer-use",
)

GROQ_EXCLUDED_SUBSTRINGS = (
    "whisper",
    "audio",
    "guard",
    "tts",
    "playai",
    "orpheus",
    "speech",
    "embed",
    "vision",
)


def _log_ai(msg: str) -> None:
    """Log AI provider, model, HTTP status, and error details to uvicorn stdout."""
    print(f"[QNX-Pilot AI] {msg}", flush=True)


def _clean_error_body(body: str) -> str:
    """Extract a concise human-readable message from an upstream API error body (never raw JSON)."""
    text = (body or "").strip()
    if not text:
        return "Upstream provider returned an empty error response."
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"]).strip()[:200]
            if parsed.get("message"):
                return str(parsed["message"]).strip()[:200]
            if parsed.get("detail"):
                return str(parsed["detail"]).strip()[:200]
    except Exception:
        pass
    first_line = text.splitlines()[0].strip()
    if first_line.startswith("{") or first_line.startswith("<"):
        return "Upstream AI service returned an invalid or overloaded response."
    return first_line[:200]


class _ProviderHttpError(RuntimeError):
    """Structured upstream provider HTTP error used for Auto fallback decisions."""

    def __init__(self, provider: str, model: str, status_code: int, body: str) -> None:
        self.provider = provider
        self.model = model
        self.status_code = status_code
        self.body = body
        clean = _clean_error_body(body)
        super().__init__(f"{provider} HTTP {status_code} on '{model}': {clean}")


class _ProviderTimeoutError(RuntimeError):
    """Structured upstream provider timeout error (eligible for Circuit Breaker failover)."""

    def __init__(self, provider: str, model: str, seconds: float) -> None:
        self.provider = provider
        self.model = model
        self.seconds = seconds
        super().__init__(f"{provider} request timed out after {seconds:.0f}s on '{model}'.")


class _ProviderNetworkError(RuntimeError):
    """Structured upstream provider network error (eligible for Circuit Breaker failover)."""

    def __init__(self, provider: str, model: str, detail: str) -> None:
        self.provider = provider
        self.model = model
        self.detail = detail
        super().__init__(f"{provider} network error on '{model}': {detail}")


class _CloudFailoverExhausted(RuntimeError):
    """Raised when a provider has no healthy candidates left in this request."""

    def __init__(self, provider: str, reason: str) -> None:
        self.provider = provider
        self.reason = reason
        super().__init__(reason)


def is_model_in_cooldown(model_id: str) -> bool:
    """Return True if a model is currently in Circuit Breaker cooldown."""
    expiry = model_cooldowns.get(model_id)
    if expiry is None:
        return False
    if time.monotonic() >= expiry:
        model_cooldowns.pop(model_id, None)
        return False
    return True


def mark_model_cooldown(
    model_id: str,
    reason: str,
    ttl_seconds: float = MODEL_COOLDOWN_SECONDS,
) -> None:
    """Place an unhealthy model into 5-minute Circuit Breaker cooldown."""
    model_cooldowns[model_id] = time.monotonic() + ttl_seconds
    _log_ai(
        f"circuit_open model={model_id} cooldown={int(ttl_seconds)}s reason={reason}"
    )


def clear_model_cooldowns() -> None:
    """Clear all Circuit Breaker cooldowns and discovery caches."""
    model_cooldowns.clear()
    _discovery_cache.clear()


def _cache_key(provider: str, secret_or_url: str) -> tuple[str, str]:
    digest = hashlib.sha256(secret_or_url.encode("utf-8")).hexdigest()[:12]
    return (provider.lower().strip(), digest)


def clear_resolved_model_cache(provider: str | None = None) -> None:
    """Clear cached Auto-resolved models (e.g., when user updates Settings)."""
    if provider is None:
        _resolved_model_cache.clear()
        _discovery_cache.clear()
        model_cooldowns.clear()
        return
    p = provider.lower().strip()
    for key in [k for k in _resolved_model_cache if k[0] == p]:
        _resolved_model_cache.pop(key, None)
    for key in [k for k in _discovery_cache if k[0] == p]:
        _discovery_cache.pop(key, None)


def get_cached_resolved_model(settings: AppSettings) -> str | None:
    """Return the currently active or session-cached model name for UI display."""
    p = (settings.ai_provider or "none").lower().strip()
    if p == "none":
        return "zero-key-local"
    if p == "gemini":
        if settings.gemini_model and settings.gemini_model.lower().strip() != "auto":
            return settings.gemini_model.strip()
        if settings.gemini_api_key:
            return _resolved_model_cache.get(_cache_key("gemini", settings.gemini_api_key))
        return None
    if p == "groq":
        if settings.groq_model and settings.groq_model.lower().strip() != "auto":
            return settings.groq_model.strip()
        if settings.groq_api_key:
            return _resolved_model_cache.get(_cache_key("groq", settings.groq_api_key))
        return None
    if p == "ollama":
        if settings.ollama_model and settings.ollama_model.lower().strip() != "auto":
            return settings.ollama_model.strip()
        return _resolved_model_cache.get(_cache_key("ollama", settings.ollama_url.rstrip("/")))
    if p == "custom":
        return settings.custom_model.strip() or None
    return None


def load_qnx_rules() -> str:
    """Read QNX 8.0 technical rules injected into every LLM prompt."""
    if RULES_FILE.exists():
        return RULES_FILE.read_text(encoding="utf-8")
    return "Target QNX Neutrino 8.0 x86_64 using qcc -Vgcc_ntox86_64."


def _strip_code_fences(text: str) -> str:
    """Strip leading/trailing markdown code fences (```json, ```c, ```) cleanly."""
    cleaned = text.strip()
    fence_match = re.match(
        r"^```(?:json|JSON|c|C|cpp|C\+\+)?\s*\n?(.*?)\n?```$",
        cleaned,
        re.DOTALL,
    )
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _try_parse_json_payload(raw_text: str) -> dict[str, Any] | None:
    """Attempt to parse a JSON object from raw or markdown-fenced LLM output."""
    candidates: list[str] = [raw_text.strip(), _strip_code_fences(raw_text)]
    for block in re.findall(r"```(?:json|JSON)?\s*\n?(.*?)```", raw_text, re.DOTALL):
        candidates.append(block.strip())

    # Also inspect outermost {...} span if surrounded by prose
    first_brace = raw_text.find("{")
    last_brace = raw_text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(raw_text[first_brace : last_brace + 1].strip())

    for cand in candidates:
        if not cand or not cand.startswith("{"):
            continue
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def _extract_c_code(text: str) -> tuple[str | None, str]:
    """
    Robustly parse AI output into (code, explanation).
    Supports:
      1. Strict JSON or ```json ... ``` objects with explanation + fixed_code/code keys
      2. Plain text + ```c ... ``` (or unlabeled ``` ... ```) code blocks
      3. Truncated/unclosed ```c code blocks
      4. Raw C source code without fences
    """
    raw = (text or "").strip()
    if not raw:
        return None, ""

    # 1. Try JSON payload first (with markdown fences stripped)
    parsed = _try_parse_json_payload(raw)
    if parsed is not None:
        raw_code = (
            parsed.get("fixed_code")
            or parsed.get("code")
            or parsed.get("source_code")
            or parsed.get("c_code")
        )
        raw_exp = (
            parsed.get("explanation")
            or parsed.get("root_cause")
            or parsed.get("summary")
            or parsed.get("reason")
            or ""
        )
        if isinstance(raw_code, str) and raw_code.strip():
            clean_code = _strip_code_fences(raw_code).strip() + "\n"
            exp_text = str(raw_exp).strip()
            return clean_code, exp_text
        if isinstance(raw_exp, str) and raw_exp.strip():
            return None, raw_exp.strip()

    # 2. Match explicit ```c / ```C / ```cpp or generic ``` code block
    match = re.search(r"```(?:c|C|cpp|C\+\+)?\s*\n(.*?)```", raw, re.DOTALL)
    if match:
        code = match.group(1).strip() + "\n"
        explanation = (raw[: match.start()] + raw[match.end() :]).strip()
        explanation = re.sub(r"\n{3,}", "\n\n", explanation)
        return code, explanation

    # 3. Handle truncated/unclosed trailing ```c block
    unclosed = re.search(r"```(?:c|C|cpp|C\+\+)?\s*\n(.*)$", raw, re.DOTALL)
    if unclosed and ("#include" in unclosed.group(1) or "int main" in unclosed.group(1)):
        code = unclosed.group(1).strip() + "\n"
        explanation = raw[: unclosed.start()].strip()
        return code, explanation

    # 4. Raw C code returned directly without fences
    if re.match(r"^(?:/\*|//|#include\b)", raw) and "main(" in raw:
        return raw + "\n", ""

    return None, raw


# ---------------------------------------------------------------------------
# Live Model Discovery & Dynamic Ranking
# ---------------------------------------------------------------------------

def _extract_version_tuple(model_id: str) -> tuple[int, int]:
    """Extract numeric major.minor version from a model ID for dynamic sorting."""
    m = re.search(r"(?:gemini|llama|qwen|gemma|mistral|deepseek)[^0-9]*?(\d+)(?:\.(\d+))?", model_id.lower())
    if not m:
        m = re.search(r"(\d+)\.(\d+)", model_id)
    if not m:
        return (0, 0)
    major = int(m.group(1))
    minor = int(m.group(2)) if m.group(2) is not None else 0
    return (major, minor)


def _rank_gemini_model(model_id: str) -> tuple[Any, ...]:
    """Rank Gemini models so newest flash / flash-lite models come first."""
    low = model_id.lower()
    is_flash = "flash" in low
    is_lite = "lite" in low
    version = _extract_version_tuple(low)
    is_stable = not any(tok in low for tok in ("exp", "preview", "thinking"))
    is_alias = not bool(re.search(r"-\d{3,4}$", low))
    is_latest = low.endswith("-latest")
    # Higher tuple sorts earlier (reverse=True):
    # 1. flash/flash-lite first (highest chance of active free-tier quota)
    # 2. newest version first
    # 3. stable before preview/exp
    # 4. standard flash slightly ahead of flash-lite (both ahead of pro/other)
    # 5. clean alias ahead of dated snapshot
    return (
        1 if is_flash else 0,
        version[0],
        version[1],
        1 if is_stable else 0,
        0 if is_lite else 1,
        1 if is_alias else 0,
        1 if is_latest else 0,
        low,
    )


async def discover_gemini_models(api_key: str) -> list[dict[str, Any]]:
    """Query Gemini v1beta models endpoint, filter for text generateContent, and rank."""
    if not api_key:
        raise ValueError(
            "Gemini API key is not configured. Add your Gemini API key in Settings, "
            "or switch to 'Zero-Key (Local Rules)' mode."
        )
    url = f"https://generativelanguage.googleapis.com/v1beta/models?pageSize=100&key={api_key}"
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=AI_DISCOVERY_TIMEOUT) as client:
        try:
            resp = await client.get(url)
        except httpx.TimeoutException as exc:
            _log_ai("provider=gemini model=models:list status=TIMEOUT error=Discovery timed out after 6s")
            raise _ProviderTimeoutError("Gemini", "models:list", 6.0) from exc
        except httpx.RequestError as exc:
            _log_ai(f"provider=gemini model=models:list status=NET_ERR error={exc}")
            raise _ProviderNetworkError("Gemini", "models:list", str(exc)) from exc
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code != 200:
            _log_ai(f"provider=gemini model=models:list status={resp.status_code} elapsed={elapsed_ms}ms error={resp.text[:200]}")
            raise _ProviderHttpError("Gemini", "models:list", resp.status_code, resp.text)
        data = resp.json()
        _log_ai(f"provider=gemini model=models:list status=200 elapsed={elapsed_ms}ms count={len(data.get('models') or [])}")

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in data.get("models") or []:
        methods = item.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        raw_name = item.get("name", "")
        model_id = raw_name.removeprefix("models/").strip()
        if not model_id or model_id in seen:
            continue
        low = model_id.lower()
        if any(bad in low for bad in GEMINI_EXCLUDED_SUBSTRINGS):
            continue
        seen.add(model_id)
        candidates.append(
            {
                "id": model_id,
                "display_name": item.get("displayName") or model_id,
                "tier": "flash" if "flash" in low else "general",
            }
        )

    candidates.sort(key=lambda m: _rank_gemini_model(m["id"]), reverse=True)
    return candidates


def _rank_groq_model(item: dict[str, Any]) -> tuple[Any, ...]:
    """Rank Groq models to prioritize newest active Llama/Qwen/general instruct models."""
    low = item["id"].lower()
    if "llama" in low or "qwen" in low:
        family_tier = 2
    elif any(k in low for k in ("deepseek", "mistral", "gemma", "kimi", "gpt", "mixtral")):
        family_tier = 1
    else:
        family_tier = 0

    is_instruct = any(k in low for k in ("versatile", "instruct", "instant", "it"))
    is_compound = "compound" in low
    version = _extract_version_tuple(low)
    created = int(item.get("created") or 0)

    return (
        0 if is_compound else 1,
        family_tier,
        1 if is_instruct else 0,
        version[0],
        version[1],
        created,
        low,
    )


async def discover_groq_models(api_key: str) -> list[dict[str, Any]]:
    """Query Groq OpenAI-compatible models endpoint, filter non-chat models, and rank."""
    if not api_key:
        raise ValueError(
            "Groq API key is not configured. Add your Groq API key in Settings, "
            "or switch to 'Zero-Key (Local Rules)' mode."
        )
    url = "https://api.groq.com/openai/v1/models"
    headers = {"Authorization": f"Bearer {api_key}"}
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=AI_DISCOVERY_TIMEOUT) as client:
        try:
            resp = await client.get(url, headers=headers)
        except httpx.TimeoutException as exc:
            _log_ai("provider=groq model=models:list status=TIMEOUT error=Discovery timed out after 6s")
            raise _ProviderTimeoutError("Groq", "models:list", 6.0) from exc
        except httpx.RequestError as exc:
            _log_ai(f"provider=groq model=models:list status=NET_ERR error={exc}")
            raise _ProviderNetworkError("Groq", "models:list", str(exc)) from exc
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code != 200:
            _log_ai(f"provider=groq model=models:list status={resp.status_code} elapsed={elapsed_ms}ms error={resp.text[:200]}")
            raise _ProviderHttpError("Groq", "models:list", resp.status_code, resp.text)
        data = resp.json()
        _log_ai(f"provider=groq model=models:list status=200 elapsed={elapsed_ms}ms count={len(data.get('data') or [])}")

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in data.get("data") or []:
        if item.get("active") is False:
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id or model_id in seen:
            continue
        low = model_id.lower()
        if any(bad in low for bad in GROQ_EXCLUDED_SUBSTRINGS):
            continue
        seen.add(model_id)
        candidates.append(
            {
                "id": model_id,
                "display_name": model_id,
                "created": item.get("created") or 0,
                "owned_by": item.get("owned_by") or "",
            }
        )

    candidates.sort(key=_rank_groq_model, reverse=True)
    return candidates


async def discover_ollama_models(ollama_url: str) -> list[dict[str, Any]]:
    """Query local Ollama tags endpoint and rank coder/general chat models first."""
    base = ollama_url.rstrip("/")
    url = f"{base}/api/tags"
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.get(url)
        except httpx.ConnectError as exc:
            raise RuntimeError(
                f"Could not connect to local Ollama at {base}. "
                "Start Ollama (`ollama serve`) or switch AI provider in Settings."
            ) from exc
        if resp.status_code != 200:
            raise _ProviderHttpError("Ollama", "api/tags", resp.status_code, resp.text)
        data = resp.json()

    candidates: list[dict[str, Any]] = []
    for item in data.get("models") or []:
        model_id = str(item.get("name") or "").strip()
        if not model_id:
            continue
        low = model_id.lower()
        if "embed" in low:
            continue
        candidates.append(
            {
                "id": model_id,
                "display_name": model_id,
                "size": item.get("size") or 0,
            }
        )

    candidates.sort(
        key=lambda m: (
            1 if any(k in m["id"].lower() for k in ("coder", "code", "qwen", "llama", "deepseek")) else 0,
            m["id"].lower(),
        ),
        reverse=True,
    )
    return candidates


async def list_provider_models(
    settings: AppSettings,
    provider: str | None = None,
    api_key_override: str | None = None,
    ollama_url_override: str | None = None,
) -> dict[str, Any]:
    """List live discovered models for the selected provider."""
    p = (provider or settings.ai_provider or "none").lower().strip()
    if p == "none":
        return {
            "provider": "none",
            "models": [
                {
                    "id": "zero-key-local",
                    "display_name": "Zero-Key Local QNX Rules",
                }
            ],
            "resolved_model": "zero-key-local",
        }
    if p == "gemini":
        key = api_key_override if api_key_override is not None else settings.gemini_api_key
        models = await discover_gemini_models(key)
        cached = _resolved_model_cache.get(_cache_key("gemini", key)) if key else None
        return {
            "provider": "gemini",
            "models": models,
            "resolved_model": cached,
        }
    if p == "groq":
        key = api_key_override if api_key_override is not None else settings.groq_api_key
        models = await discover_groq_models(key)
        cached = _resolved_model_cache.get(_cache_key("groq", key)) if key else None
        return {
            "provider": "groq",
            "models": models,
            "resolved_model": cached,
        }
    if p == "ollama":
        url = (ollama_url_override or settings.ollama_url).rstrip("/")
        models = await discover_ollama_models(url)
        cached = _resolved_model_cache.get(_cache_key("ollama", url))
        return {
            "provider": "ollama",
            "models": models,
            "resolved_model": cached,
        }
    if p == "custom":
        custom_id = settings.custom_model.strip()
        return {
            "provider": "custom",
            "models": (
                [{"id": custom_id, "display_name": custom_id}] if custom_id else []
            ),
            "resolved_model": custom_id or None,
        }
    raise ValueError(f"Unsupported AI provider: {p}")


# ---------------------------------------------------------------------------
# Provider API Invocation & Automatic Fallback
# ---------------------------------------------------------------------------

async def _call_gemini(
    system_prompt: str,
    user_prompt: str,
    api_key: str,
    model: str,
) -> str:
    if not api_key:
        raise ValueError(
            "Gemini API key is not configured. Add your Gemini API key in Settings, "
            "or switch to 'Zero-Key (Local Rules)' mode."
        )
    clean_model = model.removeprefix("models/").strip()
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{clean_model}:generateContent?key={api_key}"
    )
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.25,
            "maxOutputTokens": 4096,
        },
    }
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=AI_REQUEST_TIMEOUT) as client:
        try:
            resp = await client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            _log_ai(f"provider=gemini model={clean_model} status=TIMEOUT error=Request timed out after 6s")
            raise _ProviderTimeoutError("Gemini", clean_model, 6.0) from exc
        except httpx.RequestError as exc:
            _log_ai(f"provider=gemini model={clean_model} status=NET_ERR error={exc}")
            raise _ProviderNetworkError("Gemini", clean_model, str(exc)) from exc

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code != 200:
            _log_ai(
                f"provider=gemini model={clean_model} status={resp.status_code} "
                f"elapsed={elapsed_ms}ms error={resp.text[:220]}"
            )
            raise _ProviderHttpError("Gemini", clean_model, resp.status_code, resp.text)
        _log_ai(f"provider=gemini model={clean_model} status=200 elapsed={elapsed_ms}ms")
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"Gemini model '{clean_model}' returned no candidates.")
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts).strip()


async def _call_groq(
    system_prompt: str,
    user_prompt: str,
    api_key: str,
    model: str,
) -> str:
    if not api_key:
        raise ValueError(
            "Groq API key is not configured. Add your Groq API key in Settings, "
            "or switch to 'Zero-Key (Local Rules)' mode."
        )
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "temperature": 0.25,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=AI_REQUEST_TIMEOUT) as client:
        try:
            resp = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            _log_ai(f"provider=groq model={model} status=TIMEOUT error=Request timed out after 6s")
            raise _ProviderTimeoutError("Groq", model, 6.0) from exc
        except httpx.RequestError as exc:
            _log_ai(f"provider=groq model={model} status=NET_ERR error={exc}")
            raise _ProviderNetworkError("Groq", model, str(exc)) from exc

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code != 200:
            _log_ai(
                f"provider=groq model={model} status={resp.status_code} "
                f"elapsed={elapsed_ms}ms error={resp.text[:220]}"
            )
            raise _ProviderHttpError("Groq", model, resp.status_code, resp.text)
        _log_ai(f"provider=groq model={model} status=200 elapsed={elapsed_ms}ms")
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()


async def _call_ollama(
    system_prompt: str,
    user_prompt: str,
    ollama_url: str,
    model: str,
) -> str:
    base = ollama_url.rstrip("/")
    url = f"{base}/api/chat"
    payload = {
        "model": model,
        "stream": False,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=OLLAMA_REQUEST_TIMEOUT) as client:
        try:
            resp = await client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            _log_ai(f"provider=ollama model={model} status=TIMEOUT error=Request timed out after 12s")
            raise _ProviderTimeoutError("Ollama", model, 12.0) from exc
        except httpx.RequestError as exc:
            _log_ai(f"provider=ollama model={model} status=CONN_ERR error={exc}")
            raise _ProviderNetworkError("Ollama", model, str(exc)) from exc
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code != 200:
            _log_ai(
                f"provider=ollama model={model} status={resp.status_code} "
                f"elapsed={elapsed_ms}ms error={resp.text[:220]}"
            )
            raise _ProviderHttpError("Ollama", model, resp.status_code, resp.text)
        _log_ai(f"provider=ollama model={model} status=200 elapsed={elapsed_ms}ms")
        data = resp.json()
        return data.get("message", {}).get("content", "").strip()


async def _get_discovered_models_cached(
    provider: str,
    credential_or_url: str,
    discover_fn: Any,
) -> list[dict[str, Any]]:
    """Fetch ranked live models with a short 5-minute discovery cache."""
    ck = _cache_key(provider, credential_or_url)
    cached = _discovery_cache.get(ck)
    now = time.monotonic()
    if cached and cached[0] > now:
        return cached[1]
    models = await discover_fn()
    _discovery_cache[ck] = (now + DISCOVERY_CACHE_TTL_SECONDS, models)
    return models


async def _run_with_auto_fallback(
    provider: str,
    credential_or_url: str,
    requested_model: str,
    discover_fn: Any,
    call_fn: Any,
) -> tuple[str, str]:
    """
    Production Circuit Breaker & Same-Request Failover:
      - Manual custom model ID: invoked directly; failures still record cooldown & raise clean failover error.
      - Auto mode ("auto"): skips models in 300s cooldown, tries up to MAX_FALLBACK_ATTEMPTS (4)
        healthy candidates in the same request, and places failed models into 300s cooldown immediately.
    """
    manual = requested_model.strip()
    if manual and manual.lower() != "auto":
        _log_ai(f"provider={provider.lower()} mode=custom model={manual}")
        try:
            text = await call_fn(manual)
            return text, manual
        except _ProviderHttpError as exc:
            if exc.status_code in FALLBACK_HTTP_STATUSES:
                mark_model_cooldown(manual, f"HTTP_{exc.status_code}")
                raise _CloudFailoverExhausted(provider, f"{manual} (HTTP {exc.status_code})") from exc
            raise
        except _ProviderTimeoutError as exc:
            mark_model_cooldown(manual, f"TIMEOUT_{exc.seconds:.0f}s")
            raise _CloudFailoverExhausted(provider, f"{manual} (timeout {exc.seconds:.0f}s)") from exc
        except _ProviderNetworkError as exc:
            mark_model_cooldown(manual, "NET_ERR")
            raise _CloudFailoverExhausted(provider, f"{manual} (network error)") from exc

    ck = _cache_key(provider, credential_or_url)
    cached_model = _resolved_model_cache.get(ck)

    tried_errors: list[str] = []
    tried_ids: set[str] = set()
    attempts = 0

    # 1. Try session-cached model first ONLY if it is healthy (not in cooldown)
    if cached_model:
        if is_model_in_cooldown(cached_model):
            _log_ai(f"provider={provider.lower()} mode=auto skip_cached_cooldown model={cached_model}")
            _resolved_model_cache.pop(ck, None)
            tried_ids.add(cached_model)
        else:
            attempts += 1
            tried_ids.add(cached_model)
            _log_ai(
                f"provider={provider.lower()} mode=auto attempt={attempts}/{MAX_FALLBACK_ATTEMPTS} "
                f"model={cached_model} (cached)"
            )
            try:
                text = await call_fn(cached_model)
                return text, cached_model
            except _ProviderHttpError as exc:
                if exc.status_code not in FALLBACK_HTTP_STATUSES:
                    raise
                _resolved_model_cache.pop(ck, None)
                mark_model_cooldown(cached_model, f"HTTP_{exc.status_code}")
                tried_errors.append(f"{cached_model} (HTTP {exc.status_code})")
            except _ProviderTimeoutError as exc:
                _resolved_model_cache.pop(ck, None)
                mark_model_cooldown(cached_model, f"TIMEOUT_{exc.seconds:.0f}s")
                tried_errors.append(f"{cached_model} (timeout {exc.seconds:.0f}s)")
            except _ProviderNetworkError:
                _resolved_model_cache.pop(ck, None)
                mark_model_cooldown(cached_model, "NET_ERR")
                tried_errors.append(f"{cached_model} (network error)")

    # 2. Discover & filter out all models currently in cooldown, then try up to MAX_FALLBACK_ATTEMPTS (4)
    remaining = MAX_FALLBACK_ATTEMPTS - attempts
    if remaining > 0:
        try:
            discovered = await _get_discovered_models_cached(provider, credential_or_url, discover_fn)
        except (_ProviderHttpError, _ProviderTimeoutError, _ProviderNetworkError) as exc:
            raise _CloudFailoverExhausted(provider, f"model discovery failed: {exc}") from exc

        healthy_ids = [
            m["id"]
            for m in discovered
            if m["id"] not in tried_ids and not is_model_in_cooldown(m["id"])
        ][:remaining]

        for candidate in healthy_ids:
            attempts += 1
            tried_ids.add(candidate)
            _log_ai(
                f"provider={provider.lower()} mode=auto attempt={attempts}/{MAX_FALLBACK_ATTEMPTS} "
                f"model={candidate}"
            )
            try:
                text = await call_fn(candidate)
                _resolved_model_cache[ck] = candidate
                return text, candidate
            except _ProviderHttpError as exc:
                if exc.status_code in FALLBACK_HTTP_STATUSES:
                    mark_model_cooldown(candidate, f"HTTP_{exc.status_code}")
                    tried_errors.append(f"{candidate} (HTTP {exc.status_code})")
                    continue
                raise
            except _ProviderTimeoutError as exc:
                mark_model_cooldown(candidate, f"TIMEOUT_{exc.seconds:.0f}s")
                tried_errors.append(f"{candidate} (timeout {exc.seconds:.0f}s)")
                continue
            except _ProviderNetworkError:
                mark_model_cooldown(candidate, "NET_ERR")
                tried_errors.append(f"{candidate} (network error)")
                continue

    summary = ", ".join(tried_errors) if tried_errors else "all discovered models currently in cooldown"
    _log_ai(f"provider={provider.lower()} mode=auto status=EXHAUSTED detail={summary}")
    raise _CloudFailoverExhausted(provider, summary)


def normalize_openai_chat_url(base_url: str) -> str:
    """Normalize an OpenAI-compatible base URL to its /chat/completions endpoint."""
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned or not re.match(r"^https?://", cleaned, re.IGNORECASE):
        raise ValueError(
            "Invalid Custom Base URL. Provide a full http:// or https:// endpoint (e.g., https://api.openai.com/v1)."
        )
    if cleaned.lower().endswith("/chat/completions"):
        return cleaned
    return f"{cleaned}/chat/completions"


async def _call_custom_openai(
    system_prompt: str,
    user_prompt: str,
    base_url: str,
    api_key: str,
    model: str,
) -> str:
    """Invoke any OpenAI-compatible /chat/completions endpoint with strict 6s timeout."""
    clean_model = (model or "").strip()
    if not clean_model:
        raise _CloudFailoverExhausted("Custom", "Custom Model ID is not configured.")

    try:
        url = normalize_openai_chat_url(base_url)
    except ValueError as exc:
        _log_ai(f"provider=custom model={clean_model} status=INVALID_URL error={exc}")
        raise _CloudFailoverExhausted("Custom", str(exc)) from exc

    headers = {"Content-Type": "application/json"}
    if api_key and api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    payload = {
        "model": clean_model,
        "temperature": 0.25,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=AI_REQUEST_TIMEOUT) as client:
        try:
            resp = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            _log_ai(f"provider=custom model={clean_model} url={url} status=TIMEOUT error=Timed out after 6s")
            mark_model_cooldown(clean_model, "TIMEOUT_6s")
            raise _CloudFailoverExhausted("Custom", f"{clean_model} timed out after 6s") from exc
        except httpx.RequestError as exc:
            _log_ai(f"provider=custom model={clean_model} url={url} status=NET_ERR error={exc}")
            mark_model_cooldown(clean_model, "NET_ERR")
            raise _CloudFailoverExhausted("Custom", f"{clean_model} network/URL error") from exc

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code != 200:
            clean_err = _clean_error_body(resp.text)
            _log_ai(
                f"provider=custom model={clean_model} url={url} status={resp.status_code} "
                f"elapsed={elapsed_ms}ms error={clean_err}"
            )
            if resp.status_code in FALLBACK_HTTP_STATUSES:
                mark_model_cooldown(clean_model, f"HTTP_{resp.status_code}")
            raise _CloudFailoverExhausted(
                "Custom", f"{clean_model} (HTTP {resp.status_code}: {clean_err})"
            )

        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("Missing choices[0].message.content")
        except Exception as exc:
            _log_ai(f"provider=custom model={clean_model} status=BAD_PAYLOAD error={exc}")
            raise _CloudFailoverExhausted("Custom", f"{clean_model} returned an unexpected response") from exc

        _log_ai(f"provider=custom model={clean_model} status=200 elapsed={elapsed_ms}ms")
        return content.strip()


async def _dispatch_single_provider(
    provider: str,
    system_prompt: str,
    user_prompt: str,
    settings: AppSettings,
    api_key_override: str | None = None,
    model_override: str | None = None,
    base_url_override: str | None = None,
) -> tuple[str, str]:
    p = provider.lower().strip()
    if p == "gemini":
        key = api_key_override if api_key_override is not None else settings.gemini_api_key
        requested = (model_override if model_override is not None else settings.gemini_model) or "auto"
        return await _run_with_auto_fallback(
            provider="Gemini",
            credential_or_url=key,
            requested_model=requested,
            discover_fn=lambda: discover_gemini_models(key),
            call_fn=lambda m: _call_gemini(system_prompt, user_prompt, key, m),
        )
    if p == "groq":
        key = api_key_override if api_key_override is not None else settings.groq_api_key
        requested = (model_override if model_override is not None else settings.groq_model) or "auto"
        return await _run_with_auto_fallback(
            provider="Groq",
            credential_or_url=key,
            requested_model=requested,
            discover_fn=lambda: discover_groq_models(key),
            call_fn=lambda m: _call_groq(system_prompt, user_prompt, key, m),
        )
    if p == "ollama":
        url = settings.ollama_url.rstrip("/")
        requested = (model_override if model_override is not None else settings.ollama_model) or "auto"
        return await _run_with_auto_fallback(
            provider="Ollama",
            credential_or_url=url,
            requested_model=requested,
            discover_fn=lambda: discover_ollama_models(url),
            call_fn=lambda m: _call_ollama(system_prompt, user_prompt, url, m),
        )
    if p == "custom":
        base_url = base_url_override if base_url_override is not None else settings.custom_base_url
        key = api_key_override if api_key_override is not None else settings.custom_api_key
        model_id = (model_override if model_override is not None else settings.custom_model) or ""
        text = await _call_custom_openai(system_prompt, user_prompt, base_url, key, model_id)
        return text, model_id.strip()
    raise ValueError(f"Unsupported AI provider: {provider}")


async def _dispatch_llm(
    provider: str,
    system_prompt: str,
    user_prompt: str,
    settings: AppSettings,
    api_key_override: str | None = None,
    model_override: str | None = None,
    base_url_override: str | None = None,
) -> tuple[str, str, str]:
    """
    Dispatch with cross-provider failover:
      1. Try primary provider (with Circuit Breaker + up to 4 healthy candidates).
      2. If primary exhausts or is saturated, automatically fail over to any secondary
         configured cloud provider (e.g., Groq key saved alongside Gemini).
      3. Returns (raw_text, resolved_model, effective_provider), or raises _CloudFailoverExhausted
         so the caller seamlessly activates the Local Fallback Engine.
    """
    primary = (provider or settings.ai_provider or "none").lower().strip()
    try:
        raw, resolved = await _dispatch_single_provider(
            primary,
            system_prompt,
            user_prompt,
            settings,
            api_key_override,
            model_override,
            base_url_override,
        )
        return raw, resolved, primary
    except _CloudFailoverExhausted as primary_exc:
        # Check secondary configured cloud providers for automatic cross-provider failover
        secondary_candidates: list[str] = []
        if primary != "groq" and settings.groq_api_key.strip():
            secondary_candidates.append("groq")
        if primary != "gemini" and settings.gemini_api_key.strip():
            secondary_candidates.append("gemini")

        for sec in secondary_candidates:
            _log_ai(
                f"cross_provider_failover from={primary} to={sec} reason={primary_exc.reason}"
            )
            try:
                raw, resolved = await _dispatch_single_provider(
                    sec, system_prompt, user_prompt, settings, None, "auto"
                )
                return raw, resolved, sec
            except (_CloudFailoverExhausted, ValueError) as sec_exc:
                _log_ai(f"cross_provider_failover_failed provider={sec} reason={sec_exc}")
                continue
        raise primary_exc


# ---------------------------------------------------------------------------
# Zero-Key Local Rule-Based Engine ("none" mode)
# ---------------------------------------------------------------------------

def _local_generate_code(prompt: str) -> dict[str, Any]:
    """Generate a grounded QNX 8.0 C program locally without any API key."""
    lower = prompt.lower()

    if any(k in lower for k in ("ipc", "message", "channel", "msgsend", "msgreceive", "pulse")):
        code = """#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <pthread.h>
#include <sys/neutrino.h>
#include <sys/netmgr.h>

typedef struct {
    int id;
    char payload[64];
} request_msg_t;

typedef struct {
    int status;
    char reply[64];
} reply_msg_t;

static int g_chid = -1;

static void *server_thread(void *arg) {
    (void)arg;
    for (int i = 0; i < 3; i++) {
        request_msg_t req;
        int rcvid = MsgReceive(g_chid, &req, sizeof(req), NULL);
        if (rcvid == -1) {
            fprintf(stderr, "MsgReceive failed: %s\\n", strerror(errno));
            break;
        }
        printf("[Server] Received #%d: %s\\n", req.id, req.payload);
        fflush(stdout);

        reply_msg_t rep = { .status = 0 };
        snprintf(rep.reply, sizeof(rep.reply), "ACK #%d from QNX 8.0 microkernel", req.id);
        MsgReply(rcvid, EOK, &rep, sizeof(rep));
    }
    return NULL;
}

int main(void) {
    g_chid = ChannelCreate(0);
    if (g_chid == -1) {
        fprintf(stderr, "ChannelCreate failed: %s\\n", strerror(errno));
        return EXIT_FAILURE;
    }

    pthread_t srv;
    pthread_create(&srv, NULL, server_thread, NULL);

    int coid = ConnectAttach(ND_LOCAL_NODE, 0, g_chid, _NTO_SIDE_CHANNEL, 0);
    if (coid == -1) {
        fprintf(stderr, "ConnectAttach failed: %s\\n", strerror(errno));
        ChannelDestroy(g_chid);
        return EXIT_FAILURE;
    }

    for (int i = 1; i <= 3; i++) {
        request_msg_t req = { .id = i };
        snprintf(req.payload, sizeof(req.payload), "Telemetry packet %d", i);
        reply_msg_t rep;

        if (MsgSend(coid, &req, sizeof(req), &rep, sizeof(rep)) == -1) {
            fprintf(stderr, "MsgSend failed: %s\\n", strerror(errno));
        } else {
            printf("[Client] Reply: %s (status=%d)\\n", rep.reply, rep.status);
        }
    }

    pthread_join(srv, NULL);
    ConnectDetach(coid);
    ChannelDestroy(g_chid);
    return EXIT_SUCCESS;
}
"""
        explanation = (
            "Zero-Key Local Mode generated a native QNX 8.0 microkernel IPC example using "
            "`ChannelCreate`, `ConnectAttach`, `MsgSend`, `MsgReceive`, and `MsgReply` "
            "(no `-lpthread` needed on QNX). Configure Gemini, Groq, or Ollama in Settings "
            "for free-form AI generation."
        )
        return {
            "code": code,
            "explanation": explanation,
            "provider": "none",
            "resolved_model": "zero-key-local",
        }

    if any(k in lower for k in ("slog", "log", "logger", "telemetry")):
        code = """#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/slog2.h>

int main(void) {
    slog2_buffer_set_config_t cfg;
    slog2_buffer_t handles[1];

    cfg.num_buffers = 1;
    cfg.verbosity_level = SLOG2_INFO;
    cfg.buffer_set_name = "qnx_pilot_demo";
    cfg.buffer_config[0].buffer_name = "main";
    cfg.buffer_config[0].num_pages = 2;

    if (slog2_register(&cfg, handles, 0) == -1) {
        fprintf(stderr, "slog2_register failed\\n");
        return EXIT_FAILURE;
    }

    for (int i = 1; i <= 3; i++) {
        slog2f(handles[0], 100 + i, SLOG2_INFO,
               "QNX-Pilot AI structured log event #%d from PID %d", i, getpid());
        printf("Logged slog2 event #%d\\n", i);
    }

    printf("Refresh Microkernel Telemetry -> slog2info to inspect these logs.\\n");
    return EXIT_SUCCESS;
}
"""
        explanation = (
            "Zero-Key Local Mode generated a QNX 8.0 `slog2` structured logger. "
            "QNX-Pilot AI automatically appends `-lslog2` when `<sys/slog2.h>` is detected."
        )
        return {
            "code": code,
            "explanation": explanation,
            "provider": "none",
            "resolved_model": "zero-key-local",
        }

    if any(k in lower for k in ("thread", "priority", "sched", "fifo", "rtos", "timer")):
        code = """#include <stdio.h>
#include <stdlib.h>
#include <pthread.h>
#include <sched.h>
#include <time.h>

static void *worker(void *arg) {
    int prio = *(int *)arg;
    struct sched_param sp;
    int policy = 0;
    pthread_getschedparam(pthread_self(), &policy, &sp);
    printf("[Worker] Requested prio=%d, Active prio=%d (policy=%d)\\n",
           prio, sp.sched_priority, policy);
    fflush(stdout);
    return NULL;
}

int main(void) {
    int prios[2] = { 12, 20 };
    pthread_t tids[2];

    for (int i = 0; i < 2; i++) {
        pthread_attr_t attr;
        struct sched_param param = { .sched_priority = prios[i] };
        pthread_attr_init(&attr);
        pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
        pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
        pthread_attr_setschedparam(&attr, &param);

        if (pthread_create(&tids[i], &attr, worker, &prios[i]) != 0) {
            fprintf(stderr, "Failed to create thread with priority %d\\n", prios[i]);
        }
        pthread_attr_destroy(&attr);
    }

    for (int i = 0; i < 2; i++) {
        pthread_join(tids[i], NULL);
    }
    return EXIT_SUCCESS;
}
"""
        explanation = (
            "Zero-Key Local Mode generated a deterministic QNX 8.0 `SCHED_FIFO` multi-threaded "
            "example with `PTHREAD_EXPLICIT_SCHED` enabled."
        )
        return {
            "code": code,
            "explanation": explanation,
            "provider": "none",
            "resolved_model": "zero-key-local",
        }

    # Default clean QNX 8.0 diagnostic skeleton
    code = """#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <time.h>
#include <sys/utsname.h>

int main(void) {
    struct utsname uts;
    if (uname(&uts) == 0) {
        printf("OS: %s %s (%s)\\n", uts.sysname, uts.release, uts.machine);
    }
    printf("PID: %d\\n", getpid());

    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    struct timespec req = { .tv_sec = 0, .tv_nsec = 5000000L }; /* 5 ms */
    nanosleep(&req, NULL);
    clock_gettime(CLOCK_MONOTONIC, &t1);

    long long elapsed_us =
        (t1.tv_sec - t0.tv_sec) * 1000000LL + (t1.tv_nsec - t0.tv_nsec) / 1000LL;
    printf("5ms nanosleep measured: %lld us\\n", elapsed_us);
    return EXIT_SUCCESS;
}
"""
    explanation = (
        "Zero-Key Local Mode generated a QNX 8.0 baseline C program with `uname()` and "
        "`CLOCK_MONOTONIC` timing. For custom AI code generation from arbitrary prompts, "
        "enable Gemini (free tier), Groq (free tier), or local Ollama in Settings."
    )
    return {
        "code": code,
        "explanation": explanation,
        "provider": "none",
        "resolved_model": "zero-key-local",
    }


def _patch_missing_semicolons(code: str, error_output: str) -> tuple[str, list[str]]:
    """Patch common qcc 'expected ; before ...' syntax errors by inspecting reported line numbers."""
    lines = code.splitlines()
    patched_lines: list[int] = []

    # Match GCC/qcc diagnostic: <file>.c:<line>:<col>: error: expected ';' before ...
    for match in re.finditer(r":(\d+):\d+:\s*error:\s*expected\s*['`‘];['`’]", error_output):
        err_line_no = int(match.group(1))
        if err_line_no < 1 or err_line_no > len(lines):
            continue

        # GCC typically reports missing ';' at the start of the NEXT token/line
        # Search err_line_no - 1 (previous line) first, then err_line_no itself
        target_idx: int | None = None
        for idx in range(err_line_no - 2, max(-1, err_line_no - 6), -1):
            stripped = lines[idx].strip()
            if not stripped or stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
                continue
            if stripped.startswith("#") or stripped.endswith((";", "{", "}", ":", ",")):
                break
            target_idx = idx
            break

        if target_idx is None:
            idx = err_line_no - 1
            stripped = lines[idx].strip()
            if stripped and not stripped.startswith("#") and not stripped.endswith((";", "{", "}", ":")):
                target_idx = idx

        if target_idx is not None and (target_idx + 1) not in patched_lines:
            # Preserve inline trailing // comment if present
            line_text = lines[target_idx]
            comment_pos = line_text.find("//")
            if comment_pos != -1:
                before = line_text[:comment_pos].rstrip()
                after = line_text[comment_pos:]
                if not before.endswith(";"):
                    lines[target_idx] = f"{before}; {after}"
                    patched_lines.append(target_idx + 1)
            else:
                lines[target_idx] = line_text.rstrip() + ";"
                patched_lines.append(target_idx + 1)

    if not patched_lines:
        return code, []
    return "\n".join(lines) + ("\n" if code.endswith("\n") else ""), [
        f"Patched missing semicolon (`;`) at line {', '.join(str(n) for n in patched_lines)}."
    ]


def _local_fix_code(
    code: str,
    error_output: str,
    from_cloud_fallback: bool = False,
) -> dict[str, Any]:
    """Rule-based QNX 8.0 static diagnostics and auto-fixes without any API key."""
    hints: list[str] = []
    fixed = code

    # 1. Replace forbidden Linux-only headers
    if "<sys/epoll.h>" in fixed or "epoll" in error_output:
        hints.append(
            "Replaced Linux-only `<sys/epoll.h>` with POSIX `<poll.h>` (or use native QNX pulses/channels `<sys/neutrino.h>`)."
        )
        fixed = fixed.replace("#include <sys/epoll.h>", "#include <poll.h>")

    if "<sys/sysinfo.h>" in fixed or "sysinfo.h" in error_output:
        hints.append(
            "Replaced Linux-only `<sys/sysinfo.h>` with `<sys/utsname.h>`."
        )
        fixed = fixed.replace("#include <sys/sysinfo.h>", "#include <sys/utsname.h>")

    # 2. Auto-add missing standard QNX/POSIX headers
    header_rules = [
        (("printf(", "fprintf(", "snprintf(", "perror(", "fflush("), "<stdio.h>", "standard I/O"),
        (("EXIT_SUCCESS", "EXIT_FAILURE", "malloc(", "free("), "<stdlib.h>", "standard library utilities"),
        (("strerror(", "memset(", "memcpy(", "strlen("), "<string.h>", "string/memory helpers"),
        (("getpid(", "getppid(", "usleep(", "sleep("), "<unistd.h>", "POSIX process/sleep APIs"),
        (("errno",), "<errno.h>", "`errno`"),
        (("clock_gettime(", "clock_getres(", "nanosleep(", "CLOCK_MONOTONIC"), "<time.h>", "POSIX monotonic clocks"),
        (("uname(", "struct utsname"), "<sys/utsname.h>", "`uname()`"),
        (("pthread_create(", "pthread_join(", "pthread_mutex"), "<pthread.h>", "POSIX threads (built into QNX libc; no `-lpthread` needed)"),
        (("SCHED_FIFO", "SCHED_RR", "sched_param"), "<sched.h>", "RTOS scheduling policies"),
        (("ChannelCreate(", "ConnectAttach(", "MsgSend(", "MsgReceive(", "MsgReply("), "<sys/neutrino.h>", "native QNX microkernel IPC"),
        (("ND_LOCAL_NODE",), "<sys/netmgr.h>", "`ND_LOCAL_NODE`"),
        (("slog2_register(", "slog2f(", "SLOG2_INFO"), "<sys/slog2.h>", "`slog2` logging (auto-linked with `-lslog2`)"),
    ]
    added_headers: list[str] = []
    for symbols, header, desc in header_rules:
        if any(sym in fixed for sym in symbols) and header not in fixed:
            added_headers.append(f"#include {header}")
            hints.append(f"Added missing `#include {header}` for {desc}.")
    if added_headers:
        fixed = "\n".join(added_headers) + "\n" + fixed

    # 3. Auto-patch missing semicolons reported by qcc
    if "expected ';'" in error_output or "expected ‘;’" in error_output:
        fixed, semi_hints = _patch_missing_semicolons(fixed, error_output)
        if semi_hints:
            hints.extend(semi_hints)
        else:
            hints.append("Compiler reported a missing semicolon (`;`). Check the line number shown in Build Diagnostics.")

    # 4. Scheduling & timeout diagnostics
    if "pthread_attr_setschedparam" in fixed and "PTHREAD_EXPLICIT_SCHED" not in fixed:
        hints.append(
            "QNX/POSIX ignores thread priority attributes unless "
            "`pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED)` is set."
        )

    if "timeout" in error_output.lower() or "timed out" in error_output.lower():
        hints.append(
            "Execution hit the 15-second safety timeout. Ensure loops have a finite exit condition "
            "and IPC server threads stop after handling expected messages."
        )

    if not hints:
        hints.append(
            "No automatic local syntax/header patch matched this error. "
            "Check the exact `qcc` line and column number in Build Diagnostics."
        )

    header_line = (
        f"{CLOUD_SATURATED_NOTICE}\n\n"
        if from_cloud_fallback
        else "Zero-Key QNX 8.0 Diagnostics:\n"
    )
    explanation = header_line + "\n".join(f"- {h}" for h in hints)
    return {
        "explanation": explanation,
        "fixed_code": fixed if fixed != code else None,
        "provider": "none",
        "resolved_model": "local-fallback" if from_cloud_fallback else "zero-key-local",
        "fallback_used": from_cloud_fallback,
    }


def _local_analyze_telemetry(telemetry: dict[str, Any]) -> dict[str, Any]:
    """Rule-based QNX microkernel telemetry health analysis without an API key."""
    summary = telemetry.get("summary") or {}
    threads = telemetry.get("threads") or []
    slog_lines = telemetry.get("slog2_lines") or []

    notes: list[str] = []
    free_mb = summary.get("free_memory_mb")
    total_mb = summary.get("total_memory_mb")
    if free_mb is not None and total_mb:
        pct_free = (free_mb / total_mb) * 100.0
        status = "Healthy" if pct_free > 25 else "Low Memory Warning"
        notes.append(
            f"**Memory ({status}):** {summary.get('free_memory')} free of {summary.get('total_memory')} ({pct_free:.1f}% free)."
        )
    else:
        notes.append("**Memory:** Run Refresh Telemetry while connected to QNX 8.0 to inspect memory pools.")

    proc_count = summary.get("process_count", 0)
    thread_count = summary.get("thread_count", 0)
    cpu_count = summary.get("cpu_count", 0)
    notes.append(
        f"**Microkernel Load:** {proc_count} processes and {thread_count} threads across {cpu_count or 'N/A'} vCPU(s)."
    )

    high_prio = [t for t in threads if t.get("priority_num", 0) >= 50]
    if high_prio:
        top_names = ", ".join(
            f"`{t['name']}` (prio {t['priority']})" for t in high_prio[:4]
        )
        notes.append(
            f"**High-Priority Real-Time Threads (>=50):** {top_names}. "
            "Keep user test threads below priority 30 so system drivers and SSH remain responsive."
        )

    error_logs = [
        line for line in slog_lines
        if any(tok in line.lower() for tok in ("err", "fail", "crit", "warn"))
    ]
    if error_logs:
        notes.append(
            f"**slog2 Alerts:** Found {len(error_logs)} warning/error entries in recent logs. "
            f"Latest: `{error_logs[-1][:140]}`"
        )
    else:
        notes.append(
            f"**slog2 Status:** {len(slog_lines)} recent system log entries inspected with no obvious error keywords."
        )

    return {
        "analysis": "\n\n".join(notes),
        "provider": "none",
        "resolved_model": "zero-key-local",
    }


# ---------------------------------------------------------------------------
# Public Async Copilot Functions
# ---------------------------------------------------------------------------

async def generate_qnx_code(
    prompt: str,
    settings: AppSettings,
    provider: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    active_provider = (provider or settings.ai_provider or "none").lower().strip()
    if active_provider == "none":
        return _local_generate_code(prompt)

    rules = load_qnx_rules()
    system_prompt = (
        "You are QNX-Pilot AI, an expert QNX Neutrino 8.0 RTOS C systems engineer.\n"
        "Follow these strict technical rules:\n\n"
        f"{rules}\n\n"
        "Output format:\n"
        "1. Provide one complete, self-contained, compilable C source file inside a ```c ... ``` code block.\n"
        "2. Follow it with a concise 2-3 sentence explanation of the QNX 8.0 APIs used."
    )
    user_prompt = f"Write a QNX Neutrino 8.0 C program for this request:\n\n{prompt}"

    try:
        raw, resolved_model, effective_provider = await _dispatch_llm(
            active_provider, system_prompt, user_prompt, settings, api_key, model, base_url
        )
    except _CloudFailoverExhausted:
        _log_ai("safety_net_fallback endpoint=generate resolved_model=local-fallback")
        local_res = _local_generate_code(prompt)
        local_res["explanation"] = f"{CLOUD_SATURATED_NOTICE}\n\n{local_res['explanation']}"
        local_res["resolved_model"] = "local-fallback"
        local_res["fallback_used"] = True
        return local_res

    code, explanation = _extract_c_code(raw)
    return {
        "code": code,
        "explanation": explanation or "Generated QNX 8.0 C source code.",
        "provider": effective_provider,
        "resolved_model": resolved_model,
    }


async def fix_qnx_code(
    code: str,
    error_output: str,
    settings: AppSettings,
    provider: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    active_provider = (provider or settings.ai_provider or "none").lower().strip()
    if active_provider == "none":
        return _local_fix_code(code, error_output, from_cloud_fallback=False)

    rules = load_qnx_rules()
    system_prompt = (
        "You are QNX-Pilot AI, an expert QNX Neutrino 8.0 RTOS C debugger.\n"
        "Follow these strict technical rules:\n\n"
        f"{rules}\n\n"
        "Output format:\n"
        "1. Briefly explain the root cause of the compiler or runtime error in plain English.\n"
        "2. Provide the complete fixed C source file inside a ```c ... ``` code block."
    )
    user_prompt = (
        f"Broken QNX 8.0 C code:\n```c\n{code}\n```\n\n"
        f"Compiler/Runtime Error Output:\n```\n{error_output}\n```\n\n"
        "Explain the root cause and return the fixed C code."
    )

    try:
        raw, resolved_model, effective_provider = await _dispatch_llm(
            active_provider, system_prompt, user_prompt, settings, api_key, model, base_url
        )
    except _CloudFailoverExhausted:
        _log_ai("safety_net_fallback endpoint=fix resolved_model=local-fallback")
        return _local_fix_code(code, error_output, from_cloud_fallback=True)

    fixed_code, explanation = _extract_c_code(raw)
    return {
        "explanation": explanation or "Analyzed error and produced a fix.",
        "fixed_code": fixed_code,
        "provider": effective_provider,
        "resolved_model": resolved_model,
    }


async def analyze_qnx_telemetry(
    telemetry: dict[str, Any],
    settings: AppSettings,
    provider: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    active_provider = (provider or settings.ai_provider or "none").lower().strip()
    if active_provider == "none":
        return _local_analyze_telemetry(telemetry)

    rules = load_qnx_rules()
    system_prompt = (
        "You are QNX-Pilot AI, a QNX Neutrino 8.0 RTOS performance and microkernel analyst.\n"
        "Given `pidin info`, active threads/priorities, and `slog2info` output, provide a concise, "
        "high-signal RTOS health report covering: (1) Memory & CPU headroom, "
        "(2) Thread scheduling/priorities, and (3) Notable slog2 events or anomalies.\n"
        "Keep it under 200 words using crisp bullet points.\n\n"
        f"Reference rules:\n{rules}"
    )

    raw_info = (telemetry.get("raw_pidin_info") or "")[:2000]
    raw_threads = (telemetry.get("raw_pidin_threads") or "")[:3000]
    raw_slog = (telemetry.get("raw_slog2") or "")[:3000]
    user_prompt = (
        f"=== pidin info ===\n{raw_info}\n\n"
        f"=== pidin threads ===\n{raw_threads}\n\n"
        f"=== slog2info ===\n{raw_slog}"
    )

    try:
        raw, resolved_model, effective_provider = await _dispatch_llm(
            active_provider, system_prompt, user_prompt, settings, api_key, model, base_url
        )
    except _CloudFailoverExhausted:
        _log_ai("safety_net_fallback endpoint=analyze-telemetry resolved_model=local-fallback")
        local_res = _local_analyze_telemetry(telemetry)
        local_res["analysis"] = f"{CLOUD_SATURATED_NOTICE}\n\n{local_res['analysis']}"
        local_res["resolved_model"] = "local-fallback"
        local_res["fallback_used"] = True
        return local_res

    return {
        "analysis": raw,
        "provider": effective_provider,
        "resolved_model": resolved_model,
    }
