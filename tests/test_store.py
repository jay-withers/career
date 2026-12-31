"""The local-file fallback; `fake_secrets` keeps the container URLs empty."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest

from career import settings as settings_module
from career import store
from career.model import Profile, Role


def test_load_profile_with_no_local_file_yields_empty_document() -> None:
    profile, etag = store.load_profile()

    assert profile == Profile()
    assert etag is None


def test_update_profile_persists_across_loads() -> None:
    role = Role(company="Acme", title="Engineer", started=date(2020, 1, 1))

    store.update_profile(lambda p: p.with_role(role))
    reloaded, _ = store.load_profile()

    assert reloaded.roles == (role,)


def test_update_jobs_persists_across_loads() -> None:
    from datetime import UTC, datetime

    from career.model import JobListing

    listing = JobListing(
        source="reed",
        external_id="42",
        title="Engineer",
        company="Acme",
        location="Remote",
        url="https://example.com",
        description="",
        posted_date=None,
        fetched_at=datetime(2024, 1, 1, tzinfo=UTC),
    )

    store.update_jobs(lambda j: j.with_listings((listing,)))
    reloaded, _ = store.load_jobs()

    assert reloaded.listings == (listing,)


class _FakeBlob:
    """Just the read a raw load makes."""

    def __init__(self, content: bytes | None = None, error: Exception | None = None) -> None:
        self.content = content
        self.properties = SimpleNamespace(etag='"0x1"')
        self.error = error

    def download_blob(self) -> _FakeBlob:
        from azure.core.exceptions import ResourceNotFoundError

        if self.error is not None:
            raise self.error
        if self.content is None:
            missing = ResourceNotFoundError("no such blob")
            missing.error_code = "BlobNotFound"  # type: ignore[attr-defined]
            raise missing
        return self

    def readall(self) -> bytes:
        assert self.content is not None
        return self.content


def _use_blob(monkeypatch: pytest.MonkeyPatch, blob: _FakeBlob) -> list[tuple[str, str]]:
    asked: list[tuple[str, str]] = []

    def fake(container_url: str, blob_name: str) -> _FakeBlob:
        asked.append((container_url, blob_name))
        return blob

    monkeypatch.setenv("PROFILE_CONTAINER_URL", "https://acct.blob.core.windows.net/profile")
    settings_module.settings.cache_clear()
    monkeypatch.setattr(store, "_blob", fake)
    return asked


def test_load_profile_raw_returns_the_blob_exactly_as_stored(monkeypatch) -> None:
    """The backup copies bytes, not this version's re-serialisation of them."""
    asked = _use_blob(monkeypatch, _FakeBlob(b'{"roles": [],  "odd spacing": 1}'))
    assert store.load_profile_raw() == b'{"roles": [],  "odd spacing": 1}'
    assert asked == [("https://acct.blob.core.windows.net/profile", "profile.json")]


def test_load_profile_raw_of_a_blob_that_never_existed_is_none(monkeypatch) -> None:
    _use_blob(monkeypatch, _FakeBlob())
    assert store.load_profile_raw() is None


def test_load_profile_raw_does_not_swallow_a_storage_error(monkeypatch) -> None:
    from azure.core.exceptions import HttpResponseError

    _use_blob(monkeypatch, _FakeBlob(error=HttpResponseError("storage is having a day")))
    with pytest.raises(HttpResponseError):
        store.load_profile_raw()


def test_load_profile_raw_reads_the_local_file_without_a_container() -> None:
    assert store.load_profile_raw() is None
    store.save_profile(Profile())
    assert store.load_profile_raw() == Profile().to_json().encode("utf-8")


# --- the integrity guard --------------------------------------------------------


def _backwards(profile: Profile) -> Profile:
    role = Role(company="Acme", title="Engineer", started=date(2020, 1, 1), ended=date(2019, 1, 1))
    return profile.with_role(role)


def test_a_broken_profile_is_refused_before_storage_is_touched(monkeypatch) -> None:
    from appkit.integrity import IntegrityError

    def no_storage(*_args: object) -> None:
        raise AssertionError("storage was reached")

    monkeypatch.setattr(store, "_blob", no_storage)
    with pytest.raises(IntegrityError, match="ends before it starts"):
        store.save_profile(_backwards(Profile()))


def test_update_profile_refuses_a_change_that_breaks_a_rule() -> None:
    from appkit.integrity import IntegrityError

    good = Profile(roles=(Role(company="Acme", title="Engineer", started=date(2020, 1, 1)),))
    store.save_profile(good)
    with pytest.raises(IntegrityError):
        store.update_profile(_backwards)
    assert store.load_profile()[0] == good


def test_a_violation_already_stored_does_not_block_unrelated_edits() -> None:
    """Otherwise one old bad date makes the profile read-only, its fix included."""
    import pathlib

    path = pathlib.Path(settings_module.settings().local_profile_path)
    path.write_text(_backwards(Profile()).to_json(), encoding="utf-8")
    store.update_profile(lambda p: replace(p, extra_skills=("Terraform",)))
    assert store.load_profile()[0].extra_skills == ("Terraform",)


def test_a_stored_violation_that_moves_up_does_not_block_a_delete() -> None:
    from appkit.integrity import IntegrityError

    good = Role(company="Acme", title="Engineer", started=date(2020, 1, 1))
    bad = replace(good, company="Globex", ended=date(2019, 1, 1))
    store.save_profile(Profile(roles=(good, bad)), tolerated=["roles[1]: ends before it starts"])

    # A second one is still refused, though there is one to tolerate.
    with pytest.raises(IntegrityError, match=r"roles\[2\]"):
        store.update_profile(lambda p: p.with_role(bad))

    store.update_profile(lambda p: p.without_role_at(0))
    assert store.load_profile()[0].roles == (bad,)


def test_update_jobs_refuses_a_duplicate_listing() -> None:
    from datetime import UTC, datetime

    from appkit.integrity import IntegrityError

    from career.model import JobListing, JobsDocument

    listing = JobListing(
        source="reed",
        external_id="7",
        title="t",
        company="c",
        location="l",
        url="u",
        description="",
        posted_date=None,
        fetched_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    with pytest.raises(IntegrityError, match="stored 2 times"):
        store.update_jobs(lambda jobs: JobsDocument(listings=(listing, listing)))
    assert store.load_jobs()[0] == JobsDocument()
