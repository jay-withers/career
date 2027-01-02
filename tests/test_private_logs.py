"""What career logs on Container Apps holds nothing typed, stored or searched for."""

from __future__ import annotations

import logging
import pathlib
import sys
import traceback
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from pyrage import x25519

from career import backup, selfcheck, telemetry
from career import settings as settings_module
from career.api.main import create_app

from .test_backup import BUCKET, FakeR2

PRIVATE = "Zqmarker"


@pytest.fixture
def configure(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """`configure_logging` as in a fresh process, which pytest's own handlers would stop."""

    def start() -> None:
        root = logging.getLogger()
        monkeypatch.setattr(root, "handlers", [])
        monkeypatch.setattr(root, "level", root.level)
        monkeypatch.setattr(sys, "excepthook", sys.excepthook)
        telemetry.configure_logging()

    return start


def _raise_private() -> None:
    """An exception with a cause and a group, each with a message that quotes the profile."""
    try:
        try:
            int(PRIVATE)
        except ValueError as exc:
            raise KeyError(PRIVATE) from exc
    except KeyError as exc:
        raise ExceptionGroup(PRIVATE, [exc, OSError(PRIVATE)]) from None


def _log(configure: Callable[[], None], capsys: pytest.CaptureFixture[str]) -> str:
    configure()
    try:
        _raise_private()
    except ExceptionGroup:
        logging.getLogger("career").exception("save failed")
    return capsys.readouterr().out


@pytest.mark.parametrize("marker", ["CONTAINER_APP_NAME", "CONTAINER_APP_JOB_NAME"])
def test_a_traceback_has_each_exceptions_type_and_lines_but_not_its_message(
    configure: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    marker: str,
) -> None:
    monkeypatch.setenv(marker, "career")
    out = _log(configure, capsys)
    for shown in ("ValueError", "KeyError", "OSError", "ExceptionGroup", "in _raise_private"):
        assert shown in out
    assert PRIVATE not in out


def test_on_a_laptop_a_traceback_keeps_its_messages(
    configure: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    assert f"KeyError: '{PRIVATE}'" in _log(configure, capsys)


@pytest.mark.parametrize("explicit", [True, False])
def test_a_chained_traceback_is_laid_out_as_python_prints_it(
    configure: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    explicit: bool,
) -> None:
    monkeypatch.setenv("CONTAINER_APP_NAME", "career")
    configure()
    try:
        try:
            raise KeyError
        except KeyError as exc:
            if explicit:
                raise RuntimeError from exc
            raise RuntimeError  # noqa: B904
    except RuntimeError as exc:
        printed = "".join(traceback.format_exception(exc))
        logging.getLogger("career").exception("save failed")
    assert capsys.readouterr().out.partition("save failed\n")[2] == printed


def test_exceptions_that_refer_to_each_other_are_still_logged(
    configure: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CONTAINER_APP_NAME", "career")
    configure()
    member = ValueError(PRIVATE)
    group = ExceptionGroup(PRIVATE, [member])
    member.__context__ = group
    for exc in (group, member):
        logging.getLogger("career").error("save failed", exc_info=exc)
    out = capsys.readouterr().out
    assert out.count("save failed") == 2
    assert PRIVATE not in out


DAMAGED = {
    "a date": f'{{"roles": [{{"company": "A", "title": "B", "started": "{PRIVATE}"}}]}}',
    "a list": f'{{"roles": ["{PRIVATE}"]}}',
    "not JSON": f"{{{PRIVATE}",
}


@pytest.fixture(params=DAMAGED)
def unreadable(request: pytest.FixtureRequest) -> None:
    """A stored profile that can't be read, which Python's error can quote."""
    pathlib.Path(settings_module.settings().local_profile_path).write_text(DAMAGED[request.param])


def test_a_failed_readiness_check_says_what_kind_of_error_and_no_more(
    unreadable: None, caplog: pytest.LogCaptureFixture
) -> None:
    with TestClient(create_app()) as client:
        assert client.get("/readyz").status_code == 503
    (line,) = [r.getMessage() for r in caplog.records if r.name == "appkit.health"]
    assert line.startswith("readiness check failed: the stored document can't be read: ")
    assert PRIVATE not in line


def test_the_selfcheck_of_an_unreadable_profile_doesnt_quote_it(
    unreadable: None, caplog: pytest.LogCaptureFixture
) -> None:
    assert selfcheck.run() == 1
    assert "FAIL storage: profile" in caplog.text
    assert PRIVATE not in caplog.text


def test_the_backup_of_an_unreadable_profile_doesnt_quote_it(
    unreadable: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    key = x25519.Identity.generate()
    monkeypatch.setenv("BACKUP_BUCKET", BUCKET)
    monkeypatch.setenv("BACKUP_R2_ENDPOINT", "https://r2.example.com")
    monkeypatch.setenv("BACKUP_AGE_RECIPIENT", str(key.to_public()))
    monkeypatch.setenv("BACKUP_AGE_DRILL_KEY", str(key))
    settings_module.settings.cache_clear()
    assert backup.run(client=FakeR2()) == 1
    assert "backup: FAIL profile.json" in caplog.text
    assert "integrity: FAIL" in caplog.text
    assert PRIVATE not in caplog.text


def test_a_failed_flush_logs_only_the_kind_of_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class Broken:
        def force_flush(self) -> None:
            raise RuntimeError(PRIVATE)

        def shutdown(self) -> None:
            pass

    monkeypatch.setattr("opentelemetry.trace.get_tracer_provider", Broken)
    monkeypatch.setattr(telemetry, "_configured", True)
    telemetry.flush()
    assert "flushing telemetry failed: RuntimeError" in caplog.text
    assert PRIVATE not in caplog.text
