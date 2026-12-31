"""Differences between Windows and the Mac that broke, or would break, the engine there. The tests
run everywhere; those about line endings can only fail on Windows."""
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from cue.config import Config, load_config
from cue.context import store
from cue.context.review import Review
from cue.context.store import ContextStore
from cue.server import watch_parent
from cue.tools import devices
from cue.translate.backends import OpenAICompatTranslator, local_url

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- printing Chinese
@pytest.mark.parametrize("encoding", ["cp1252", "cp437"])
def test_chinese_log_lines_do_not_stop_the_engine(tmp_path, encoding):
    """The app reads the engine through a pipe, which on Windows has a legacy encoding."""
    conf = tmp_path / "config.toml"
    conf.write_text('"詞彙" = 1\n', encoding="utf-8")
    p = subprocess.run(
        [sys.executable, "-m", "cue.server", "--config", str(conf), "--token-stdin"],
        cwd=ROOT, input=b"\n", capture_output=True, timeout=30,      # no token: stops after the config is read
        env={**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": encoding})
    assert "詞彙" in p.stdout.decode("utf-8"), p.stderr.decode("utf-8", "replace")
    assert b"no token on stdin" in p.stderr


@pytest.mark.parametrize("module", ["cue.tools", "bench.__main__"])
def test_tools_can_print_chinese_into_a_file(module):
    """`python -m cue.tools transcribe x.wav > out.txt`"""
    code = f"import sys, {module} as m; sys.argv = ['x', '--help']\n" \
           "try: m.main()\nexcept SystemExit: pass\nprint('聖經 📖 …')"
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=30,
                       env={**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp437"})
    assert "聖經 📖 …" in p.stdout.decode("utf-8"), p.stderr.decode("utf-8", "replace")


# ---------------------------------------------------------------- files
def test_config_saved_with_a_byte_order_mark(tmp_path):
    """Windows PowerShell and older Notepad put one at the start of a UTF-8 file."""
    f = tmp_path / "config.toml"
    f.write_text('profile = "natural"\n', encoding="utf-8-sig")
    assert load_config(f).profile == "natural"


def test_committed_files_keep_unix_line_endings(tmp_path):
    ctx = ContextStore(tmp_path)
    ctx.upsert({"en": ["love feast"], "zh_hant": "愛筵"})
    Review(ctx, tmp_path).reject("grace", "恩典", "footnotes")
    for name in ("glossary.yaml", "review.yaml"):
        assert b"\r" not in (tmp_path / "edits" / name).read_bytes()


def _busy(monkeypatch, times):
    """os.replace as on Windows while another program (antivirus, an editor) has the file open."""
    real, calls = os.replace, []

    def replace(a, b):
        calls.append(b)
        if len(calls) <= times:
            raise PermissionError(13, "Access is denied")
        real(a, b)
    monkeypatch.setattr(store.os, "replace", replace)


def test_saving_waits_for_a_file_another_program_has_open(tmp_path, monkeypatch):
    ctx = ContextStore(tmp_path)
    for save in (lambda: ctx.upsert({"en": ["love feast"], "zh_hant": "愛筵"}),
                 lambda: Review(ctx, tmp_path).reject("grace", "恩典", "footnotes")):
        with monkeypatch.context() as m:
            _busy(m, 2)
            save()
    assert "愛筵" in (tmp_path / "edits" / "glossary.yaml").read_text("utf-8")
    assert "恩典" in (tmp_path / "edits" / "review.yaml").read_text("utf-8")


def test_a_failed_save_leaves_the_old_file_and_no_scraps(tmp_path, monkeypatch):
    f = tmp_path / "glossary.yaml"
    f.write_text("old", "utf-8")
    _busy(monkeypatch, 1000)
    with pytest.raises(PermissionError):
        store._atomic_write(f, "new")
    assert f.read_text("utf-8") == "old" and list(tmp_path.iterdir()) == [f]


# ---------------------------------------------------------------- the shell going away
class _Unread:
    def read(self, n):
        raise AssertionError("a blocked read would hang the loading of DLLs")


def test_parent_watch_polls_a_windows_pipe_instead_of_blocking_on_it():
    gone, fired = threading.Event(), threading.Event()

    def peek():
        if gone.is_set():
            raise BrokenPipeError(32, "The pipe has been ended")
        return 0
    watch_parent(_Unread(), fired.set, peek=peek, every=0.01)
    assert not fired.wait(0.1)
    gone.set()
    assert fired.wait(2)


# ---------------------------------------------------------------- localhost
def test_localhost_is_the_ipv4_address_on_windows(tmp_path):
    url = "http://localhost:11434/v1"
    assert local_url(url, "win32") == "http://127.0.0.1:11434/v1"
    assert local_url(url, "darwin") == url
    for other in ("http://localhost.example.com/v1", "http://pc:11434/v1", "https://api.example.com/localhost:1/v1"):
        assert local_url(other, "win32") == other


def test_every_ollama_request_uses_that_address(tmp_path, monkeypatch):
    monkeypatch.setattr("cue.translate.backends.sys.platform", "win32")
    cfg = Config()
    tr = OpenAICompatTranslator(cfg, ContextStore(tmp_path))
    assert tr.client.base_url.host == "127.0.0.1" and tr._root == "http://127.0.0.1:11434"
    assert cfg.openai_base_url == "http://localhost:11434/v1"      # the setting itself is left alone


# ---------------------------------------------------------------- microphones
def _sound(monkeypatch, apis):
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(
        default=SimpleNamespace(device=(0, -1)),
        query_hostapis=lambda: [{"name": a} for a in apis],
        query_devices=lambda: [
            {"name": "Mic", "hostapi": i, "max_input_channels": 1, "default_samplerate": 48000.0}
            for i in range(len(apis))],
    ))


def test_device_list_tells_the_windows_copies_of_a_microphone_apart(monkeypatch, capsys):
    _sound(monkeypatch, ["MME", "Windows WASAPI"])
    devices()
    out = capsys.readouterr().out
    assert "Mic  (1 ch, 48000 Hz, MME)" in out and "Mic  (1 ch, 48000 Hz, Windows WASAPI)" in out
    _sound(monkeypatch, ["Core Audio"])
    devices()
    assert "Mic  (1 ch, 48000 Hz)" in capsys.readouterr().out
