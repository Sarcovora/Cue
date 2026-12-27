"""Choosing the translation model: the faster variant is made when missing, switching is live."""
import httpx
import pytest

from cue.config import Config
from cue.context.store import ContextStore
from cue.translate.backends import OpenAICompatTranslator
from cue.translate.models import DEFAULT, STANDARD


class Ollama:
    """A pretend Ollama: installed models, and every request it got."""

    def __init__(self, *installed, create_ok=True, broken=()):
        self.installed, self.create_ok, self.broken, self.log = list(installed), create_ok, broken, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        import json
        path, body = request.url.path, json.loads(request.content or b"{}")
        self.log.append((path, body))
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n} for n in self.installed]})
        if path == "/api/create":
            if not self.create_ok:
                return httpx.Response(400, json={"error": "no"})
            self.installed.append(body["model"] + ":latest")
            return httpx.Response(200, json={"status": "success"})
        if body.get("model") in self.broken:
            return httpx.Response(500)
        return httpx.Response(200, json={"choices": [{"message": {"content": "阿們"}}]})

    def bodies(self, path):
        return [b for p, b in self.log if p == path]

    def unloaded(self):
        return [b["model"] for b in self.bodies("/api/generate") if b.get("keep_alive") == 0]


def make(tmp_path, ollama, **kw):
    cfg = Config(translator="openai", **kw)
    tr = OpenAICompatTranslator(cfg, ContextStore(tmp_path))
    tr.client = httpx.AsyncClient(base_url=cfg.openai_base_url, transport=httpx.MockTransport(ollama))
    return cfg, tr


async def test_the_fast_variant_is_the_default_and_is_made_when_missing(tmp_path):
    ollama = Ollama("gemma4:e4b")
    cfg, tr = make(tmp_path, ollama)
    assert cfg.openai_model == DEFAULT
    await tr.warmup()
    (made,) = ollama.bodies("/api/create")
    assert (made["model"], made["from"], made["parameters"]) == (DEFAULT, STANDARD, {"draft_num_predict": 0})
    assert ollama.bodies("/v1/chat/completions")[-1]["model"] == DEFAULT


async def test_an_existing_variant_is_not_made_again(tmp_path):
    ollama = Ollama("gemma4:e4b", DEFAULT + ":latest")
    _, tr = make(tmp_path, ollama)
    await tr.warmup()
    assert not ollama.bodies("/api/create")


async def test_falls_back_to_the_standard_model_when_the_variant_cannot_be_made(tmp_path):
    ollama = Ollama("gemma4:e4b", create_ok=False)
    cfg, tr = make(tmp_path, ollama)
    await tr.warmup()
    assert cfg.openai_model == STANDARD
    assert ollama.bodies("/v1/chat/completions")[-1]["model"] == STANDARD


async def test_switch_loads_the_new_model_before_leaving_the_old_one(tmp_path):
    ollama = Ollama("gemma4:e4b", "gemma4:26b", DEFAULT + ":latest")
    cfg, tr = make(tmp_path, ollama)
    await tr.switch("gemma4:26b")
    assert cfg.openai_model == "gemma4:26b"
    steps = [(p, b.get("model"), b.get("keep_alive")) for p, b in ollama.log if p != "/api/tags"]
    assert steps == [("/v1/chat/completions", "gemma4:26b", None),
                     ("/api/generate", "gemma4:26b", None),      # the Flowing pace's standing prompt
                     ("/api/generate", DEFAULT, 0)]


async def test_models_sharing_weights_are_not_unloaded(tmp_path):
    """Regression: Ollama runs Fast and Standard as one loaded model, so unloading the old one
    unloaded the new one too, and the next phrase waited for a reload."""
    ollama = Ollama("gemma4:e4b", DEFAULT + ":latest")
    cfg, tr = make(tmp_path, ollama)
    await tr.switch(STANDARD)
    await tr.switch(DEFAULT)
    assert cfg.openai_model == DEFAULT and not ollama.unloaded()


async def test_a_failed_switch_keeps_the_current_model(tmp_path):
    ollama = Ollama("gemma4:26b", DEFAULT + ":latest", broken=("gemma4:26b",))
    cfg, tr = make(tmp_path, ollama)
    with pytest.raises(httpx.HTTPError):
        await tr.switch("gemma4:26b")
    assert cfg.openai_model == DEFAULT and not ollama.bodies("/api/generate")
    with pytest.raises(ValueError):
        await tr.switch("someone/elses-model")


async def test_choices_say_what_is_installed(tmp_path):
    _, tr = make(tmp_path, Ollama("gemma4:e4b"))
    rows = {c["id"]: c["installed"] for c in await tr.model_choices()}
    assert rows == {DEFAULT: True, STANDARD: True, "gemma4:26b": False}   # the variant can be made
    assert {c["pull"] for c in await tr.model_choices()} == {STANDARD, "gemma4:26b"}   # what to download
    # a model of one's own from config.toml is listed too, so it can be chosen again
    _, tr = make(tmp_path, Ollama("mine:7b"), openai_model="mine:7b")
    assert [c["id"] for c in await tr.model_choices()][0] == "mine:7b"
    # models with their own prompt format cannot be swapped with the others
    _, tr = make(tmp_path, Ollama("hy", "gemma4:e4b"), openai_model="hy", openai_prompt="hymt")
    assert [c["id"] for c in await tr.model_choices()] == ["hy"]


def test_model_api_and_launch_option(tmp_path):
    from fastapi.testclient import TestClient

    from cue.server import config_from_args, create_app
    app = create_app(Config(asr="none", translator="openai", packs_dir=str(tmp_path)))
    core = app.state.core
    core.translator.client = httpx.AsyncClient(
        base_url=core.cfg.openai_base_url,
        transport=httpx.MockTransport(Ollama("gemma4:e4b", "gemma4:26b", DEFAULT + ":latest")))
    c = TestClient(app)
    assert c.get("/api/model").json()["model"] == DEFAULT
    assert c.post("/api/model", json={"model": "gemma4:26b"}).json() == {"model": "gemma4:26b"}
    assert c.get("/api/model").json()["model"] == "gemma4:26b"
    assert c.post("/api/model", json={"model": "nope"}).status_code == 400
    mock = TestClient(create_app(Config(asr="none", translator="mock", packs_dir=str(tmp_path))))
    assert mock.get("/api/model").json() == {"model": None, "choices": []}

    none = str(tmp_path / "none.toml")
    assert config_from_args(["--config", none, "--model", "gemma4:e4b"]).openai_model == "gemma4:e4b"
    assert config_from_args(["--config", none, "--model", "nope"]).openai_model == DEFAULT
