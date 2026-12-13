"""LLM access with an ordered fallback chain.

Every LLM call in the app goes through `acompletion`. Tests replace it with a fake
(see tests/conftest.py), so nothing else should import litellm directly.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import litellm

from backend.core.config import cfg, get_settings

log = logging.getLogger(__name__)
litellm.suppress_debug_info = True

# Errors that will not go away by retrying the same model: skip to the next model.
FATAL_FOR_MODEL = (
    litellm.NotFoundError,
    litellm.AuthenticationError,
    litellm.PermissionDeniedError,
    litellm.BadRequestError,
)


class LLMUnavailable(RuntimeError):
    """No model in the chain produced a response."""


def _provider_key(model: str) -> tuple[bool, dict[str, Any]]:
    """Return (usable, extra kwargs) for a model based on configured credentials."""
    s = get_settings()
    provider = model.split("/", 1)[0]
    if provider == "gemini":
        return bool(s.google_api_key), {"api_key": s.google_api_key}
    if provider == "groq":
        return bool(s.groq_api_key), {"api_key": s.groq_api_key}
    if provider == "anthropic":
        return bool(s.anthropic_api_key), {"api_key": s.anthropic_api_key}
    if provider == "ollama":
        return bool(s.ollama_api_base), {"api_base": s.ollama_api_base}
    return True, {}


def available_models() -> list[str]:
    return [m for m in cfg("llm", "model_chain", default=[]) if _provider_key(m)[0]]


async def acompletion(messages: list[dict[str, str]], **kwargs: Any) -> Any:
    """Call the first healthy model in the chain.

    Transient errors (rate limits, 5xx, timeouts) move on to the next model and, after a
    full pass, back off and try the chain again. Permanent errors (unknown model, bad key)
    drop that model for the rest of this call. The response gets `_meta_model_used`,
    `_meta_attempt_count` and `_meta_wall_time` attributes.
    """
    kwargs.pop("model", None)  # model choice belongs to config, not call sites
    chain = available_models()
    if not chain:
        raise LLMUnavailable("No LLM configured: set GOOGLE_API_KEY, GROQ_API_KEY, ANTHROPIC_API_KEY or OLLAMA_API_BASE")

    passes = int(cfg("llm", "max_retries", default=3))
    backoff = float(cfg("llm", "base_backoff_s", default=1.0))
    timeout = float(cfg("llm", "request_timeout_s", default=60))
    dead: set[str] = set()
    errors: list[str] = []
    attempt = 0
    start = time.monotonic()

    for p in range(passes):
        for model in chain:
            if model in dead:
                continue
            attempt += 1
            _, extra = _provider_key(model)
            try:
                resp = await asyncio.wait_for(
                    litellm.acompletion(model=model, messages=messages, **extra, **kwargs),
                    timeout=timeout,
                )
            except FATAL_FOR_MODEL as e:
                dead.add(model)
                errors.append(f"{model}: {type(e).__name__}: {str(e)[:200]}")
                log.warning("LLM model %s unusable, skipping: %s", model, e)
                continue
            except Exception as e:  # transient
                errors.append(f"{model}: {type(e).__name__}: {str(e)[:200]}")
                log.warning("LLM model %s failed (transient): %s", model, e)
                continue
            resp._meta_model_used = model
            resp._meta_attempt_count = attempt
            resp._meta_wall_time = time.monotonic() - start
            return resp
        if len(dead) == len(chain):
            break
        if p < passes - 1:
            await asyncio.sleep(backoff * (2**p))

    raise LLMUnavailable("All models failed:\n" + "\n".join(errors[-len(chain) * 2 :]))


def text_of(resp: Any) -> str:
    return (resp.choices[0].message.content or "").strip()


def tokens_of(resp: Any) -> int:
    usage = getattr(resp, "usage", None)
    return int(getattr(usage, "total_tokens", 0) or 0)
