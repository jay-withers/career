"""`career restore`: turn a backup downloaded from R2 into the local profile."""

from __future__ import annotations

import pathlib

from appkit.restore import LocalFile, Restore

from . import integrity, store
from .settings import settings

RESTORE = Restore(
    [
        LocalFile(
            store.PROFILE_BLOB,
            "a career profile",
            "roles",
            lambda: pathlib.Path(settings().local_profile_path),
            integrity.parse_profile,
            dump=integrity.dump_profile,
            check=integrity.check_parsed_profile,
        )
    ],
    remote=lambda: "PROFILE_CONTAINER_URL" if settings().profile_container_url else "",
)


def run(path: str, *, force: bool = False) -> int:
    return RESTORE.run({store.PROFILE_BLOB: path}, force=force)
