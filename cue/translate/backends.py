"""Streaming translation backends. Each yields text deltas as they are generated."""
from __future__ import annotations

import asyncio
import json
import re
import sys
from typing import AsyncIterator, Protocol

from ..config import Config
from ..context.store import ContextStore
from .models import CHOICES, has, weights
from ..flow import flow_message, flow_system, raw_prompt
from .prompts import TranslateRequest, hymt_message, standing_prompt, user_message


class Translator(Protocol):
    name: str

    def stream(self, req: TranslateRequest) -> AsyncIterator[str]: ...
    async def warmup(self) -> None: ...


class _CachedSystem:
    """Rebuilds the standing prompt only when the context store changes."""

    def __init__(self, ctx: ContextStore, build=standing_prompt):
        self.ctx, self.build = ctx, build
        self._cache: dict[str, tuple[int, str]] = {}

    def get(self, target: str) -> str:
        v = self._cache.get(target)
        if v and v[0] == self.ctx.version:
            return v[1]
        text = self.build(target, self.ctx)
        self._cache[target] = (self.ctx.version, text)
        return text


class AnthropicTranslator:
    """Claude via the Anthropic API. The standing prompt is marked for prompt caching, so only the
    short per-fragment message is processed fresh on each call. Needs ANTHROPIC_API_KEY."""

    name = "anthropic"

    def __init__(self, cfg: Config, ctx: ContextStore):
        try:
            from anthropic import AsyncAnthropic
        except ImportError as e:   # optional extra since translation went local
            raise RuntimeError('translator "anthropic" needs: pip install -e ".[anthropic]"') from e

        self.cfg = cfg
        self.system = _CachedSystem(ctx)
        self.client = AsyncAnthropic(max_retries=1, timeout=cfg.request_timeout_s)

    def _system(self, target: str) -> list[dict]:
        return [{"type": "text", "text": self.system.get(target),
                 "cache_control": {"type": "ephemeral"}}]

    async def stream(self, req: TranslateRequest) -> AsyncIterator[str]:
        async with self.client.messages.stream(
            model=self.cfg.anthropic_model,
            max_tokens=self.cfg.max_output_tokens,
            system=self._system(req.target),
            messages=[{"role": "user", "content": user_message(req)}],
        ) as s:
            async for text in s.text_stream:
                yield text

    async def warmup(self) -> None:
        """Opens the HTTPS connection and writes the standing prompt into the cache."""
        for t in self.cfg.targets:
            await self.client.messages.create(
                model=self.cfg.anthropic_model, max_tokens=1, system=self._system(t),
                messages=[{"role": "user", "content": "<new_text>\nAmen.\n</new_text>"}],
            )


def local_url(url: str, platform: str = "") -> str:
    """On Windows, "localhost" as 127.0.0.1. It means ::1 first, where Ollama does not listen, and
    Windows takes 2 s to say so: every new connection (each phrase after a 5 s pause) would wait
    250 ms before the other address is tried. Other systems refuse at once."""
    if (platform or sys.platform) != "win32":
        return url
    return re.sub(r"^(https?://)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", url, flags=re.IGNORECASE)


class OpenAICompatTranslator:
    """Any OpenAI-compatible /chat/completions server: Ollama, LM Studio, llama.cpp server,
    mlx-lm server, vLLM, or a hosted API. Use an instruct (non-thinking) model."""

    name = "openai"

    def __init__(self, cfg: Config, ctx: ContextStore):
        import httpx

        self.cfg = cfg
        self.ctx = ctx
        self.system = _CachedSystem(ctx)
        self.flow = _CachedSystem(ctx, flow_system)
        self._raw = True               # until the server turns out not to be Ollama
        self.client = httpx.AsyncClient(
            base_url=local_url(cfg.openai_base_url).rstrip("/"),
            headers={"Authorization": f"Bearer {cfg.openai_api_key}"},
            timeout=cfg.request_timeout_s,
        )
        own = cfg.own_model or cfg.openai_model
        self._own = "" if own in CHOICES else own      # a model of the user's, from config.toml
        self._switching = asyncio.Lock()

    def _messages(self, req: TranslateRequest) -> list[dict]:
        if self.cfg.openai_prompt == "hymt":
            # translation-only models (Hy-MT2): no system prompt, their own template
            return [{"role": "user", "content": hymt_message(req, self.ctx)}]
        return [
            {"role": "system", "content": self.system.get(req.target)},
            {"role": "user", "content": user_message(req)},
        ]

    def _payload(self, req: TranslateRequest, stream: bool = True, max_tokens: int | None = None,
                 model: str | None = None):
        return {
            "model": model or self.cfg.openai_model,
            "messages": self._messages(req),
            "stream": stream,
            "temperature": 0,
            "max_tokens": max_tokens or self.cfg.max_output_tokens,
            **self.cfg.openai_extra,
        }

    async def stream(self, req: TranslateRequest) -> AsyncIterator[str]:
        async with self.client.stream("POST", "/chat/completions", json=self._payload(req)) as r:
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    delta = json.loads(data)["choices"][0]["delta"].get("content") or ""
                except (KeyError, IndexError, json.JSONDecodeError):
                    continue
                if delta:
                    yield delta

    # ---- the flow pace (cue/flow.py): continue a translation that is already on screen ----
    def can_flow(self) -> bool:
        """Needs Ollama's plain completions and a model whose chat format we know (Gemma 4)."""
        return self._raw and self.cfg.openai_prompt == "chat" and self.cfg.openai_model in CHOICES

    async def draft(self, req: TranslateRequest, shown: str, finished: bool, model: str = "",
                    timeout: float | None = None) -> str:
        """What follows `shown` in the translation of the sentence so far."""
        model = model or self.cfg.openai_model
        prompt = raw_prompt(model, self.flow.get(req.target), flow_message(req, finished), shown)
        r = await self.client.post(f"{self._root}/api/generate", timeout=timeout or self.cfg.request_timeout_s, json={
            "model": model, "prompt": prompt, "raw": True, "stream": False,
            "options": {"temperature": 0, "stop": ["<turn|>", "\n"],
                        "num_predict": self.cfg.max_output_tokens if finished else 40}})
        if r.status_code in (404, 405, 501) and "model" not in r.text:     # not Ollama; a missing model may come
            self._raw = False
        r.raise_for_status()
        return r.json()["response"]

    async def warmup(self) -> None:
        """Loads the model into memory before the service starts (slow the first time, so it gets
        the longer load timeout), and primes the server's cache with the standing prompt."""
        model = self.cfg.openai_model
        if not await self._ensure(model):
            base = CHOICES[model].base
            print(f"[translate] could not set up {model}; using {base}")
            self.cfg.openai_model = model = base
        await self._load(model)

    async def _load(self, model: str) -> None:
        for t in self.cfg.targets:
            req = TranslateRequest(target=t, new_text="Amen.")
            r = await self.client.post("/chat/completions", json=self._payload(req, False, 4, model),
                                       timeout=self.cfg.load_timeout_s)
            r.raise_for_status()
            if model in CHOICES and self.cfg.profile.startswith("flow") and self._raw:
                try:                   # its standing prompt is another one: have it ready too
                    await self.draft(req, "", True, model, timeout=self.cfg.load_timeout_s)
                except Exception as e:
                    print(f"[translate] flow pace not ready: {e!r}")

    # ---- choosing the model (Settings > Display) ----
    @property
    def _root(self) -> str:
        return local_url(self.cfg.openai_base_url).rstrip("/").removesuffix("/v1")

    async def _installed(self) -> set[str] | None:
        """Names of Ollama's models; None when the server is not Ollama or does not answer."""
        try:
            r = await self.client.get(f"{self._root}/api/tags", timeout=5)
            return {m["name"] for m in r.json()["models"]} if r.status_code < 400 else None
        except Exception:
            return None

    async def _ensure(self, model: str) -> bool:
        """Make one of Cue's variants if it is missing. False only when that was tried and failed."""
        c = CHOICES.get(model)
        if c is None or not c.base:
            return True
        installed = await self._installed()
        if installed is None or has(installed, model):
            return True
        try:
            r = await self.client.post(f"{self._root}/api/create", timeout=self.cfg.load_timeout_s,
                                       json={"model": model, "from": c.base,
                                             "parameters": c.parameters, "stream": False})
            return r.status_code < 400
        except Exception:
            return False

    async def model_choices(self) -> list[dict]:
        """The models to offer. One with its own prompt format (hymt) cannot be swapped live."""
        installed = await self._installed() or set()
        rows = [{"id": self._own, "name": self._own, "installed": True}] if self._own else []
        if self.cfg.openai_prompt != "chat":
            return rows
        return rows + [{"id": c.id, "name": c.name, "pull": c.base or c.id,
                        "installed": has(installed, c.id) or (bool(c.base) and has(installed, c.base))}
                       for c in CHOICES.values()]

    async def switch(self, model: str) -> None:
        """Change model while running: phrases keep going to the old one until the new one is
        loaded. Raises, and changes nothing, if it cannot be loaded."""
        if model not in [c["id"] for c in await self.model_choices()]:
            raise ValueError(f"unknown model {model!r}")
        async with self._switching:
            old = self.cfg.openai_model
            if model == old:
                return
            if not await self._ensure(model):
                raise ValueError(f"could not set up {model}")
            await self._load(model)
            self.cfg.openai_model = model
            if weights(old) == weights(model):
                return
            try:                       # give the old one's memory back, after its last phrase
                await self.client.post(f"{self._root}/api/generate", json={"model": old, "keep_alive": 0})
            except Exception:
                pass

    async def ping_keep_loaded(self) -> bool:
        """Ollama unloads a model after 5 idle minutes, and every request resets that timer, so a
        pause in the service (singing, prayer) would mean a ~20 s reload on the next phrase. A
        load-only request to Ollama's native API keeps it in memory. Returns False on servers
        that are not Ollama."""
        try:
            r = await self.client.post(f"{self._root}/api/generate", timeout=self.cfg.load_timeout_s,
                                       json={"model": self.cfg.openai_model,
                                             "keep_alive": self.cfg.keep_loaded})
            return r.status_code < 400
        except Exception:
            return False

    async def keep_loaded(self, every_s: float = 240) -> None:
        while await self.ping_keep_loaded():
            await asyncio.sleep(every_s)


class MockTranslator:
    """Offline stand-in for testing the pipeline and UI: swaps glossary terms in place and
    streams the result with configurable fake latency."""

    name = "mock"

    def __init__(self, cfg: Config | None, ctx: ContextStore, first_ms: int = 300, char_ms: int = 15):
        self.ctx = ctx
        self.first_ms, self.char_ms = first_ms, char_ms

    async def stream(self, req: TranslateRequest) -> AsyncIterator[str]:
        text = req.new_text
        for e in sorted(req.hits, key=lambda e: -max(len(v) for v in e.en)):
            val = e.zh_hant if req.target == "zh" else e.es
            if not val:
                continue
            for v in sorted(e.en, key=len, reverse=True):
                flags = 0 if e.case_sensitive else re.IGNORECASE
                text = re.sub(rf"(?<!\w){re.escape(v)}(?!\w)", val, text, flags=flags)
        await asyncio.sleep(self.first_ms / 1000)
        for i in range(0, len(text), 3):
            yield text[i:i + 3]
            await asyncio.sleep(self.char_ms / 1000)

    async def warmup(self) -> None:
        return None


def make_translator(cfg: Config, ctx: ContextStore) -> Translator:
    kind = cfg.translator.lower()
    if kind == "anthropic":
        return AnthropicTranslator(cfg, ctx)
    if kind in ("openai", "openai_compat", "local", "ollama"):
        return OpenAICompatTranslator(cfg, ctx)
    if kind == "mock":
        return MockTranslator(cfg, ctx)
    raise ValueError(f"unknown translator: {cfg.translator}")
