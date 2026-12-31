"""Where the profile and the job cache live: two JSON blobs, each read and written whole.

Writes carry `If-Match`, and `update()` retries once on a conflict (a tab can
race the pipeline). With no container configured each is a local file.
"""

from __future__ import annotations

import logging
import pathlib
import re
from collections import Counter
from collections.abc import Callable, Collection
from typing import Any, Protocol, Self

from appkit.integrity import IntegrityError

from . import integrity
from .model import JobsDocument, Profile
from .settings import credential, settings

logger = logging.getLogger(__name__)


PROFILE_BLOB = "profile.json"


class ConflictError(RuntimeError):
    """The document changed between being read and being written."""


class UnconfirmedError(ConflictError):
    """A write was refused, and what is stored couldn't be read to see if it had landed."""


def load_profile() -> tuple[Profile, str | None]:
    cfg = settings()
    return _load(cfg.profile_container_url, PROFILE_BLOB, cfg.local_profile_path, Profile)


def save_profile(
    profile: Profile, etag: str | None = None, *, tolerated: Collection[str] = ()
) -> str | None:
    """Write the profile, refusing one that adds a broken rule (see `_refuse`)."""
    _refuse(integrity.check_profile(profile), tolerated)
    return _save(
        settings().profile_container_url,
        PROFILE_BLOB,
        settings().local_profile_path,
        profile.to_json(),
        etag,
    )


def load_profile_raw() -> bytes | None:
    """The profile's bytes exactly as stored, for the backup, or None if never written."""
    cfg = settings()
    blob = _blob(cfg.profile_container_url, PROFILE_BLOB)
    if blob is None:
        path = pathlib.Path(cfg.local_profile_path)
        return path.read_bytes() if path.exists() else None
    found = _download(blob)
    return found[0] if found else None


def update_profile(change: Callable[[Profile], Profile]) -> Profile:
    return _update(load_profile, save_profile, change, integrity.check_profile)


def load_jobs() -> tuple[JobsDocument, str | None]:
    cfg = settings()
    return _load(cfg.jobs_container_url, "jobs.json", cfg.local_jobs_path, JobsDocument)


def save_jobs(
    jobs: JobsDocument, etag: str | None = None, *, tolerated: Collection[str] = ()
) -> str | None:
    """Write the job cache, refusing one that adds a broken rule (see `_refuse`)."""
    _refuse(integrity.check_jobs(jobs), tolerated)
    return _save(
        settings().jobs_container_url,
        "jobs.json",
        settings().local_jobs_path,
        jobs.to_json(),
        etag,
    )


def update_jobs(change: Callable[[JobsDocument], JobsDocument]) -> JobsDocument:
    return _update(load_jobs, save_jobs, change, integrity.check_jobs)


_POSITION = re.compile(r"\[\d+\]")


def _refuse(problems: list[str], tolerated: Collection[str]) -> None:
    """Raise `IntegrityError` for any problem not in `tolerated` (the stored
    document's own), before anything is sent."""
    # Deleting an entry moves the ones after it, so a stored problem can come
    # back under another position.
    moved = Counter(_POSITION.sub("[]", p) for p in tolerated if p not in problems)
    new = []
    for problem in problems:
        if problem in tolerated:
            continue
        kind = _POSITION.sub("[]", problem)
        if moved[kind]:
            moved[kind] -= 1
        else:
            new.append(problem)
    if new:
        raise IntegrityError(new)


class _Document(Protocol):
    """What `_load` needs of a document type: an empty constructor and from_json."""

    def __init__(self) -> None: ...

    @classmethod
    def from_json(cls, raw: str) -> Self: ...


def _load[T: _Document](
    container_url: str,
    blob_name: str,
    local_path: str,
    empty_type: type[T],
) -> tuple[T, str | None]:
    """Read a document and its ETag; a never-created one is empty, not a failure."""
    blob = _blob(container_url, blob_name)
    if blob is None:
        path = pathlib.Path(local_path)
        if not path.exists():
            logger.info("no local %s yet; starting empty", local_path)
            return empty_type(), None
        return empty_type.from_json(path.read_text(encoding="utf-8")), None
    found = _download(blob)
    if found is None:
        logger.info("no %s blob yet; starting empty", blob_name)
        return empty_type(), None
    raw, etag = found
    return empty_type.from_json(raw.decode("utf-8")), etag


def _download(blob: Any) -> tuple[bytes, str] | None:
    """The blob's bytes and ETag, or None if it has never been written."""
    from azure.core.exceptions import ResourceNotFoundError

    try:
        stream = blob.download_blob()
        return stream.readall(), stream.properties.etag
    except ResourceNotFoundError as exc:
        # A missing container is a 404 too, and must not read as a first run.
        if getattr(exc, "error_code", None) != "BlobNotFound":
            raise
        return None


def _save(
    container_url: str,
    blob_name: str,
    local_path: str,
    body: str,
    etag: str | None,
) -> str | None:
    """Write a document, refusing to clobber one that moved underneath us.

    `etag` None means "must be a create".
    """
    blob = _blob(container_url, blob_name)
    if blob is None:
        path = pathlib.Path(local_path)
        tmp = path.with_suffix(path.suffix + ".tmp")
        # Only its owner may read it: after a restore it is the real profile.
        tmp.unlink(missing_ok=True)
        tmp.touch(mode=0o600)
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(path)
        return None

    from azure.core import MatchConditions
    from azure.core.exceptions import ResourceExistsError, ResourceModifiedError

    encoded = body.encode("utf-8")
    try:
        if etag is None:
            result = blob.upload_blob(encoded, overwrite=False)
        else:
            result = blob.upload_blob(
                encoded,
                overwrite=True,
                etag=etag,
                match_condition=MatchConditions.IfNotModified,
            )
    except (ResourceModifiedError, ResourceExistsError) as exc:
        raise ConflictError(f"{blob_name} changed while this write was being prepared") from exc

    return result.get("etag") if isinstance(result, dict) else None


class _Save[T](Protocol):
    def __call__(
        self, document: T, etag: str | None = None, /, *, tolerated: Collection[str] = ()
    ) -> str | None: ...


def _update[T](
    load: Callable[[], tuple[T, str | None]],
    save: _Save[T],
    change: Callable[[T], T],
    check: Callable[[T], list[str]],
) -> T:
    """Read, apply `change`, write, retrying once if another writer moved the document.

    `change` must be pure: on a conflict it can run a second time.
    """
    document, etag = load()
    for attempt in (1, 2):
        already = check(document)
        updated = change(document)
        try:
            save(updated, etag, tolerated=already)
        except ConflictError as conflict:
            try:
                document, etag = load()
            except Exception as exc:
                if attempt == 2:
                    raise UnconfirmedError(str(conflict)) from exc
                raise
            # Azure's library retries a write whose reply was lost, and is refused by its own.
            if document == updated:
                logger.warning("the write was refused, but it had already been stored")
                return updated
            if attempt == 2:
                raise
            logger.warning("document changed under us, retrying against the newer one")
            continue
        return updated
    raise AssertionError("unreachable")


def _blob(container_url: str, blob_name: str):
    """A client for `blob_name` in `container_url`, or None when unconfigured."""
    if not container_url:
        return None

    from azure.storage.blob import BlobClient

    url = f"{container_url.rstrip('/')}/{blob_name}"
    return BlobClient.from_blob_url(url, credential=credential())
