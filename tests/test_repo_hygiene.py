"""This is a public repository. Fail loudly if anything private to a church, copyrighted, or
large is ever committed: local settings, models, recordings, transcripts, verse text, or anything
else in packs/user. The app's glossary changes (packs/edits/glossary.yaml) are committed on purpose."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN = [
    (r"(^|/)config\.toml$", "local settings (copy config.example.toml instead)"),
    (r"(^|/)\.env(\..*)?$", "environment secrets"),
    (r"(^|/)CLAUDE\.local\.md$", "personal Claude Code notes"),
    (r"^models/", "downloaded models"),
    (r"^packs/user/(?!README\.md$|scripture/README\.md$)", "local glossary edits or verse text"),
    (r"\.(wav|mp3|m4a|flac|ogg)$", "audio recordings"),
    (r"^(recordings|transcripts)/", "recordings or meeting transcripts"),
    (r"(?i)recv.*\.json$", "Recovery Version text (copyrighted)"),
]


def _tracked() -> list[str]:
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(["git", "ls-files", "--cached"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout
    return [ln for ln in out.splitlines() if ln]


def test_nothing_private_or_copyrighted_is_committed():
    bad = [f"{f}  ({why})" for f in _tracked() for rx, why in FORBIDDEN if re.search(rx, f)]
    assert not bad, "remove from git (git rm --cached) and keep local:\n" + "\n".join(bad)


def test_gitignore_keeps_private_files_out():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for line in ("config.toml", "models/", "packs/user/*", "packs/user/scripture/*", "*.wav",
                 "CLAUDE.local.md", "transcripts/"):
        assert line in ignore.splitlines(), f".gitignore must contain {line!r}"


@pytest.mark.parametrize("probe", [
    "config.toml", "models/x.onnx", "packs/user/glossary.yaml", "packs/user/scripture/recv_zh_hant.json",
    "recordings/sunday.wav", "transcripts/2026-12-20.jsonl", "CLAUDE.local.md", ".env",
])
def test_git_would_ignore(probe):
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    r = subprocess.run(["git", "check-ignore", "-q", "--no-index", probe], cwd=ROOT)
    assert r.returncode == 0, f"git would not ignore {probe}"


def test_glossary_edits_file_is_committed_on_purpose():
    """The app's glossary changes are shared through git; nothing else in packs/user is."""
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    r = subprocess.run(["git", "check-ignore", "-q", "--no-index", "packs/edits/glossary.yaml"], cwd=ROOT)
    assert r.returncode == 1, "packs/edits/glossary.yaml must not be ignored"
    assert any(re.search(rx, "packs/user/glossary.yaml") for rx, _ in FORBIDDEN)
    assert not any(re.search(rx, "packs/edits/glossary.yaml") for rx, _ in FORBIDDEN)
