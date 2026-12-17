"""LLM wrapper: openai.OpenAI-compatible client against the Azure OpenAI /openai/v1 endpoint, FakeLLM for tests
(LLM_MODE=fake). Names only from env: AOAI_ENDPOINT, AOAI_API_KEY, CHAT_DEPLOYMENT, EMBED_DEPLOYMENT."""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import re
import time
from collections.abc import Callable
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from common import config, metrics
from common import logging as shlog
from common.errors import InternalError, LLMFilteredError, LLMRateLimitError, LLMTimeoutError
from common.telemetry import start_span

T = TypeVar("T", bound=BaseModel)
log = shlog.get_logger("llm")
_NO_TEMPERATURE = {"flag": False}


class StructuredCall(BaseModel, Generic[T]):
    value: Any
    tokens_prompt: int = 0
    tokens_completion: int = 0


def llm_mode() -> str:
    return str(config.get("LLM_MODE", "real")).lower()


def _aoai_kwargs(*, sync: bool = False) -> tuple[bool, dict[str, Any]]:
    endpoint = (config.get("AOAI_ENDPOINT") or "").strip()
    api_key = config.get("AOAI_API_KEY")
    api_ver = (config.get("AOAI_API_VERSION") or "").strip()
    timeout = config.get_float("LLM_TIMEOUT_SEC", 30)
    kw: dict[str, Any] = {"timeout": timeout, "max_retries": 0}
    if api_key:
        kw["api_key"] = api_key
    elif endpoint:
        try:
            from azure.identity import DefaultAzureCredential, get_bearer_token_provider
            provider = get_bearer_token_provider(
                DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default"
            )
            if not endpoint.rstrip("/").endswith("/openai/v1") and api_ver:
                kw["azure_ad_token_provider"] = provider
            else:
                kw["api_key"] = provider
        except ImportError:
            pass
    if endpoint and not endpoint.rstrip("/").endswith("/openai/v1") and api_ver:
        kw["azure_endpoint"] = endpoint.rstrip("/")
        kw["api_version"] = api_ver
        return True, kw
    kw["base_url"] = endpoint or None
    return False, kw


def _client():
    import openai
    is_azure, kw = _aoai_kwargs(sync=False)
    cls = openai.AsyncAzureOpenAI if is_azure else openai.AsyncOpenAI
    return cls(**kw)


def _sync_client():
    import openai
    is_azure, kw = _aoai_kwargs(sync=True)
    cls = openai.AzureOpenAI if is_azure else openai.OpenAI
    return cls(**kw)


def _classify(e: Exception) -> str:
    import openai
    if isinstance(e, openai.RateLimitError):
        return "429"
    if isinstance(e, (openai.APITimeoutError, TimeoutError)):
        return "timeout"
    if isinstance(e, openai.BadRequestError) and "content_filter" in str(e).lower():
        return "filter"
    return "other"


def _schema_hint(model_cls: type[BaseModel]) -> str:
    return ("Return ONLY one JSON object (no markdown) that validates against this JSON Schema:\n"
            + json.dumps(model_cls.model_json_schema(), separators=(",", ":")))


def _extract_json(text: str) -> Any:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.MULTILINE).strip()
    try:
        return json.loads(t)
    except ValueError:
        a, b = t.find("{"), t.rfind("}")
        if a >= 0 and b > a:
            return json.loads(t[a:b + 1])
        raise


class LLM:
    """Real client. `structured` returns a validated Pydantic object with ONE repair retry."""

    def __init__(self, deployment: str | None = None):
        self.deployment = deployment or config.get("CHAT_DEPLOYMENT", "")
        self._c = None

    @property
    def client(self):
        if self._c is None:
            self._c = _client()
        return self._c

    async def _chat(self, messages: list[dict], agent: str, max_tokens: int, json_mode: bool) -> tuple[str, int, int]:
        cap = min(max_tokens, config.get_int("MAX_TOKENS_PER_REQUEST", 2000))
        last: Exception | None = None
        for attempt in range(3):  # initial + 2 retries (429 / timeout)
            kw: dict[str, Any] = dict(model=self.deployment, messages=messages, max_completion_tokens=cap)
            if json_mode:
                kw["response_format"] = {"type": "json_object"}
            if not _NO_TEMPERATURE["flag"]:
                kw["temperature"] = 0
            with start_span("llm.call", {"deployment": self.deployment, "kind": "chat", "attempt": attempt + 1,
                                         "agent": agent}) as span:
                try:
                    r = await self.client.chat.completions.create(**kw)
                    u = r.usage
                    tp, tc = (u.prompt_tokens, u.completion_tokens) if u else (0, 0)
                    span.set_attribute("tokens_in", tp)
                    span.set_attribute("tokens_out", tc)
                    metrics.add("sh.llm.tokens", tp, deployment=self.deployment, kind="prompt", agent=agent)
                    metrics.add("sh.llm.tokens", tc, deployment=self.deployment, kind="completion", agent=agent)
                    return (r.choices[0].message.content or ""), tp, tc
                except Exception as e:  # noqa: BLE001
                    last = e
                    if "temperature" in str(e).lower() and "unsupported" in str(e).lower() and "temperature" in kw:
                        _NO_TEMPERATURE["flag"] = True  # A21: remember, retry immediately
                        continue
                    code = _classify(e)
                    metrics.add("sh.llm.errors", code=code)
                    log.warning("llm.failed", agent=agent, status=code)
                    if code in ("429", "timeout") and attempt < 2:
                        await asyncio.sleep((1, 2)[attempt] + random.uniform(0, 0.25))
                        continue
                    break
        code = _classify(last) if last else "other"
        if code == "429":
            raise LLMRateLimitError("model rate limited")
        if code == "timeout":
            raise LLMTimeoutError("model timed out")
        if code == "filter":
            raise LLMFilteredError("model output filtered")
        raise InternalError("model call failed")

    async def structured(self, model_cls: type[T], *, system: str, user: str, agent: str = "system",
                         max_tokens: int = 800) -> StructuredCall[T]:
        msgs = [{"role": "system", "content": system + "\n\n" + _schema_hint(model_cls)},
                {"role": "user", "content": user}]
        tp = tc = 0
        for attempt in range(2):
            text, a, b = await self._chat(msgs, agent, max_tokens, json_mode=True)
            tp, tc = tp + a, tc + b
            try:
                return StructuredCall(value=model_cls.model_validate(_extract_json(text)), tokens_prompt=tp,
                                      tokens_completion=tc)
            except (ValueError, ValidationError):
                msgs = msgs + [{"role": "assistant", "content": text[:2000]},
                               {"role": "user", "content": "Return only the JSON object, valid for the schema."}]
        raise InternalError("model output did not match the schema")

    async def text(self, *, system: str, user: str, agent: str = "system", max_tokens: int = 400) -> StructuredCall:
        t, a, b = await self._chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                                   agent, max_tokens, json_mode=False)
        return StructuredCall(value=t, tokens_prompt=a, tokens_completion=b)


class FakeLLM:
    """script: {ModelClassName: obj | dict | callable(model_cls, system, user) -> obj} or one callable. Records calls."""

    def __init__(self, script: dict[str, Any] | Callable[[type, str, str], Any] | None = None):
        self.script = script or {}
        self.calls: list[dict[str, str]] = []
        self.deployment = "fake"

    async def structured(self, model_cls: type[T], *, system: str, user: str, agent: str = "system",
                         max_tokens: int = 800) -> StructuredCall[T]:
        self.calls.append({"model": model_cls.__name__, "system": system, "user": user, "agent": agent})
        v = self.script(model_cls, system, user) if callable(self.script) else self.script.get(model_cls.__name__)
        if callable(v):
            v = v(model_cls, system, user)
        if v is None:
            v = model_cls.model_construct()
        if isinstance(v, dict):
            v = model_cls.model_validate(v)
        metrics.add("sh.llm.tokens", 100, deployment="fake", kind="prompt", agent=agent)
        metrics.add("sh.llm.tokens", 50, deployment="fake", kind="completion", agent=agent)
        return StructuredCall(value=v, tokens_prompt=100, tokens_completion=50)

    async def text(self, *, system: str, user: str, agent: str = "system", max_tokens: int = 400) -> StructuredCall:
        self.calls.append({"model": "text", "system": system, "user": user, "agent": agent})
        v = self.script("text", system, user) if callable(self.script) else self.script.get("text", "ok")
        return StructuredCall(value=v, tokens_prompt=100, tokens_completion=50)


def get_llm() -> Any:
    return FakeLLM() if llm_mode() == "fake" else LLM()


# ---------------------------------------------------------------- embeddings
class Embedder:
    """Real embeddings (EMBED_DEPLOYMENT), batches of 16, sync."""

    def __init__(self, deployment: str | None = None, dimensions: int | None = None):
        self.deployment = deployment or config.get("EMBED_DEPLOYMENT", "")
        self.dimensions = dimensions
        self._c = None

    def embed(self, texts: list[str], agent: str = "system") -> list[list[float]]:
        if self._c is None:
            self._c = _sync_client()
        out: list[list[float]] = []
        for i in range(0, len(texts), 16):
            batch = texts[i:i + 16]
            kw: dict[str, Any] = dict(model=self.deployment, input=batch)
            if self.dimensions:
                kw["dimensions"] = self.dimensions
            for attempt in range(3):
                with start_span("llm.call", {"deployment": self.deployment, "kind": "embedding", "agent": agent,
                                             "attempt": attempt + 1}):
                    try:
                        r = self._c.embeddings.create(**kw)
                        break
                    except Exception as e:  # noqa: BLE001
                        code = _classify(e)
                        metrics.add("sh.llm.errors", code=code)
                        if code in ("429", "timeout") and attempt < 2:
                            time.sleep((1, 2)[attempt] + random.uniform(0, 0.25))
                            continue
                        raise (LLMRateLimitError("embedding rate limited") if code == "429" else
                               LLMTimeoutError("embedding timed out") if code == "timeout" else
                               InternalError("embedding call failed")) from e
            out.extend([d.embedding for d in r.data])
            used = r.usage.total_tokens if getattr(r, "usage", None) else 0
            metrics.add("sh.llm.tokens", used, deployment=self.deployment, kind="embedding", agent=agent)
        return out

    async def aembed(self, texts: list[str], agent: str = "system") -> list[list[float]]:
        return await asyncio.to_thread(self.embed, texts, agent)


class FakeEmbeddings:
    """Deterministic hashed bag-of-words vectors (unit tests)."""

    def __init__(self, dimensions: int = 256):
        self.dimensions = dimensions
        self.deployment = "fake-embed"

    def embed(self, texts: list[str], agent: str = "system") -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * self.dimensions
            for w in re.findall(r"[a-z0-9]+", t.lower()):
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % self.dimensions] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out

    async def aembed(self, texts: list[str], agent: str = "system") -> list[list[float]]:
        return self.embed(texts, agent)


class ResilientEmbedder:
    """Use Azure OpenAI embeddings when available, falling back to local hashed vectors for chat-only setups."""

    def __init__(self, primary: Embedder, fallback: FakeEmbeddings | None = None):
        self.primary = primary
        self.fallback = fallback or FakeEmbeddings(256)
        self._use_fallback = False

    def embed(self, texts: list[str], agent: str = "system") -> list[list[float]]:
        if self._use_fallback:
            return self.fallback.embed(texts, agent)
        try:
            return self.primary.embed(texts, agent)
        except Exception as exc:  # noqa: BLE001
            log.warning("rag.embed_fallback", status=type(exc).__name__)
            self._use_fallback = True
            return self.fallback.embed(texts, agent)

    async def aembed(self, texts: list[str], agent: str = "system") -> list[list[float]]:
        return await asyncio.to_thread(self.embed, texts, agent)


def get_embedder() -> Any:
    embed_mode = (config.get("EMBED_MODE") or "").strip().lower()
    deployment = (config.get("EMBED_DEPLOYMENT") or "").strip()
    if llm_mode() == "fake" or embed_mode == "fake" or not deployment:
        return FakeEmbeddings()
    return ResilientEmbedder(
        Embedder(deployment=deployment, dimensions=config.get_int("EMBED_DIMENSIONS", 1536)),
        FakeEmbeddings(256),
    )
