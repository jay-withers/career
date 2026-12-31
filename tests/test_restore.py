"""`career restore`: a downloaded backup becomes the local profile, with real age keys."""

from __future__ import annotations

import getpass
import json
import pathlib
import stat

import pyrage
import pytest
from pyrage import x25519

from career import settings as settings_module
from career import store
from career.cli import main
from career.seed import synthetic_profile

OWNER = x25519.Identity.generate()
DRILL = x25519.Identity.generate()
PROFILE = synthetic_profile().to_json().encode()


def _sealed(path: pathlib.Path, raw: bytes) -> str:
    path.write_bytes(pyrage.encrypt(raw, [OWNER.to_public(), DRILL.to_public()]))
    return str(path)


def _local() -> pathlib.Path:
    return pathlib.Path(settings_module.settings().local_profile_path)


@pytest.fixture
def backup(tmp_path: pathlib.Path) -> str:
    return _sealed(tmp_path / "profile.json.age", PROFILE)


@pytest.fixture(autouse=True)
def typed_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(getpass, "getpass", lambda *_a, **_k: f"{OWNER}\n")


def test_the_restored_profile_is_the_backup_and_only_its_owner_can_read_it(backup: str) -> None:
    assert main(["restore", backup]) == 0
    assert _local().read_bytes() == PROFILE
    assert stat.S_IMODE(_local().stat().st_mode) == 0o600


def test_an_edit_keeps_the_profile_readable_only_by_its_owner(backup: str) -> None:
    main(["restore", backup])
    store.save_profile(store.load_profile()[0])
    assert stat.S_IMODE(_local().stat().st_mode) == 0o600


def test_a_wrong_key_writes_nothing(
    backup: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(getpass, "getpass", lambda *_a, **_k: str(x25519.Identity.generate()))
    assert main(["restore", backup]) == 1
    assert not _local().exists()
    assert "this key doesn't open" in caplog.text


@pytest.mark.parametrize("raw", [b"not json", b'{"sessions": []}', b'{"roles": 3}'])
def test_another_apps_backup_or_a_damaged_one_writes_nothing(
    tmp_path: pathlib.Path, raw: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    assert main(["restore", _sealed(tmp_path / "other.age", raw)]) == 1
    assert not _local().exists()
    assert "is not a career profile" in caplog.text


def test_an_existing_local_profile_needs_force(backup: str) -> None:
    _local().write_text("mine")
    assert main(["restore", backup]) == 1
    assert _local().read_text() == "mine"
    assert main(["restore", backup, "--force"]) == 0
    assert _local().read_bytes() == PROFILE


def test_it_refuses_while_the_container_is_set(
    backup: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PROFILE_CONTAINER_URL", "https://real")
    settings_module.settings.cache_clear()
    assert main(["restore", backup]) == 1
    assert "PROFILE_CONTAINER_URL is set" in caplog.text


def test_a_profile_breaking_a_rule_is_restored_with_a_warning(
    tmp_path: pathlib.Path, caplog: pytest.LogCaptureFixture
) -> None:
    payload = json.loads(PROFILE)
    payload["roles"][0]["ended"] = "1990-01-01"
    assert main(["restore", _sealed(tmp_path / "p.age", json.dumps(payload).encode())]) == 0
    ended = store.load_profile()[0].roles[0].ended
    assert ended is not None and ended.year == 1990
    assert "roles[0]: ends before it starts" in caplog.text
