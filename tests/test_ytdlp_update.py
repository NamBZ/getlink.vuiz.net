import json
import os
import sys

import pytest

from app import media
from app import ytdlp_update as updater


def fake_install(path, candidate):
    for name in ("yt_dlp", "yt_dlp_ejs"):
        (path / name).mkdir(parents=True)
        (path / name / "__init__.py").write_text(f"marker = '{candidate}'", encoding="utf-8")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "ROOT", tmp_path)
    monkeypatch.setattr(updater, "BUNDLED", "2026.01.02")
    monkeypatch.setattr(updater, "latest", lambda: "2026.1.10")
    monkeypatch.setattr(updater, "install", fake_install)
    monkeypatch.setattr(updater, "verify", lambda path, candidate: "0.9.0")


def test_upgrade_and_rollback_preserve_jobs(monkeypatch):
    base = updater.BUNDLED
    updater.update()
    first = updater.active_version()
    assert first == "2026.1.10"
    assert updater.for_job(base) == base
    monkeypatch.setattr(updater, "latest", lambda: "2026.2.1")
    updater.update()
    assert updater.for_job(first) == first
    assert updater.for_job(None) == "2026.2.1"
    updater.rollback()
    updater.update()
    assert updater.for_job("2026.2.1") == first
    assert updater.active_version() == first
    monkeypatch.setattr(updater, "latest", lambda: "2026.2.2")
    updater.update()
    assert updater.active_version() == "2026.2.2"


@pytest.mark.parametrize("step", ["latest", "install", "verify"])
def test_failure_never_publishes_partial_update(monkeypatch, tmp_path, step):
    updater.update()
    monkeypatch.setattr(updater, "latest", lambda: "2026.1.11")

    def fail(*args):
        assert updater.active_version() == "2026.1.10"
        raise RuntimeError("failed")

    monkeypatch.setattr(updater, step, fail)
    with pytest.raises(RuntimeError, match="failed"):
        updater.update()
    assert updater.active_version() == "2026.1.10"
    assert not list(tmp_path.glob(".pending-*"))
    assert not (tmp_path / "2026.1.11").exists()


@pytest.mark.parametrize("candidate", ["2026.01.2", "2026.1.1", "2026.2.4.dev3", "../bad"])
def test_does_not_reinstall_or_downgrade(monkeypatch, candidate):
    monkeypatch.setattr(updater, "latest", lambda: candidate)
    monkeypatch.setattr(updater, "install", lambda *a: pytest.fail("unexpected install"))
    updater.update()
    assert updater.active_version() == updater.BUNDLED


def test_invalid_state_or_missing_ejs_uses_bundled(tmp_path):
    (tmp_path / "state.json").write_text("{")
    assert updater.active_version() == updater.BUNDLED
    updater.update()
    (tmp_path / "2026.1.10/yt_dlp_ejs/__init__.py").unlink()
    assert updater.active_version() == updater.BUNDLED


def test_old_releases_pruned_except_active_and_previous(tmp_path):
    for name in ("2026.1.10", "2026.1.11", "2026.1.12", "2026.1.13", "unrelated"):
        fake_install(tmp_path / name, name)
    updater.publish("2026.1.13", "2026.1.12")
    for path in tmp_path.iterdir():
        if path.name != "2026.1.11":
            os.utime(path, (0, 0))
    updater.prune()
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_dir()) == [
        "2026.1.11",
        "2026.1.12",
        "2026.1.13",
        "unrelated",
    ]


def test_extractor_child_uses_installed_release_only_when_requested():
    updater.update()
    output = []
    command = [sys.executable, "-c", "import yt_dlp; print(getattr(yt_dlp, 'marker', 'base'))"]
    media.execute(command, 15, lambda: None, output.append, extractor_version=updater.active_version())
    media.execute(command, 15, lambda: None, output.append)
    assert output == ["2026.1.10", "base"]


def test_source_records_version_in_private_plan(monkeypatch):
    updater.update()
    selected = []

    def extract(command, timeout, tick, consume, **kw):
        selected.append(kw["extractor_version"])
        consume(json.dumps({"data": {"_private": {}}}) if "id" not in kw["payload"] else '{"done":true}')

    monkeypatch.setattr(media, "execute", extract)
    plan = media.source("https://youtu.be/YE7VzlLtp-4")["_private"]
    assert plan["extractor_version"] == "2026.1.10"
    monkeypatch.setattr(updater, "latest", lambda: "2026.2.1")
    updater.update()
    media.source("https://youtu.be/YE7VzlLtp-4", {**plan, "id": "test", "formats": [], "output": "mp4"})
    assert selected == ["2026.1.10", "2026.1.10"]
