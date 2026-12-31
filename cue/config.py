"""Configuration: defaults, overridden by config.toml next to the project root."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    # --- server ---
    host: str = "127.0.0.1"      # use "0.0.0.0" so interpreter tablets on the LAN can connect
    port: int = 8765
    admin_token: str = ""        # required for editing context if host is not loopback-only
    token: str = ""              # set by the desktop app per launch: required on every request

    # --- speech recognition ---
    asr: str = "sherpa"          # sherpa (live mic) | wav (feed a recording) | replay (text) | none
    asr_model_dir: str = "models/sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25"
    asr_threads: int = 2
    asr_provider: str = "cpu"    # cpu | cuda | coreml (if your sherpa-onnx build supports it)
    audio_device: str = ""       # substring of device name, or index; blank = system default input
    asr_wav: str = ""            # for asr = "wav": path to a recording
    endpoint_ms: int = 1200      # silence that ends an utterance
    max_utterance_s: int = 30    # force an utterance break after this long

    # --- translation ---
    translator: str = "openai"     # openai (local via Ollama; default) | mock | anthropic (optional)
    targets: list[str] = field(default_factory=lambda: ["zh"])   # zh, es
    profile: str = "flow"          # fast | balanced | natural | flow-fast | flow | accurate  (latency vs. context)
    anthropic_model: str = "claude-haiku-5-5"
    openai_base_url: str = "http://localhost:11434/v1"   # Ollama, LM Studio, llama.cpp, mlx-lm ...
    openai_model: str = "cue-gemma4-e4b"   # gemma4:e4b without drafting (cue/translate/models.py)
    own_model: str = ""            # config.toml's model, when the app chose another at launch
    openai_api_key: str = "none"
    # extra request fields; Gemma 4 thinks by default, which is far too slow for live use
    openai_extra: dict = field(default_factory=lambda: {"reasoning_effort": "none"})
    openai_prompt: str = "chat"    # chat = Cue's system prompt | hymt = Tencent Hy-MT2 template
    max_output_tokens: int = 220
    history_pairs: int = 3
    request_timeout_s: float = 12.0
    load_timeout_s: float = 180.0  # first request loads a local model into memory (~20 s for 18 GB)
    keep_loaded: str = "30m"       # Ollama: keep the model in memory between phrases (pinged every 4 min)

    # --- context ---
    packs_dir: str = "packs"
    glossary_edits: str = ""       # the app's glossary changes; "" = <packs_dir>/edits/glossary.yaml

    def path(self, p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else ROOT / q


def load_config(path: str | Path | None = None) -> Config:
    cfg = Config()
    p = Path(path) if path else ROOT / "config.toml"
    if p.exists():
        data = tomllib.loads(p.read_text(encoding="utf-8-sig"))
        known = {f.name for f in fields(Config)}
        for k, v in data.items():
            if k in known:
                setattr(cfg, k, v)
            else:
                print(f"[config] ignoring unknown key: {k}")
    return cfg
