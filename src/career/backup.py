"""`career backup`: copy the profile off Azure, encrypted, and prove the copy restores.

Only the profile: the job cache is rebuilt by every pipeline run. Each copy is
encrypted to the owner's offline key and to a drill key in Key Vault, so every
run can decrypt what it uploaded and check it round-trips. A profile that fails
to parse is still uploaded, then fails the run.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from appkit import integrity as kit
from appkit.backup import Backup, Document

from . import integrity, store
from .settings import secret, settings

# The key prefix under daily/ and monthly/.
APP = "career"


# The bytes the last copy read, so `run` judges what is in R2, not the blob since.
_copied: list[bytes] = []


def _profile(raw: bytes) -> None:
    """What "restores" means: the copy parses. A rule-breaking profile still gets its copy."""
    _copied.append(raw)
    integrity.parse_profile(raw)


def _load() -> Callable[[], bytes | None]:
    return lambda: store.load_profile_raw()


JOB = Backup(
    APP,
    [Document(store.PROFILE_BLOB, _load(), _profile, required=True)],
    settings=settings,
    secret=secret,
)

logger = logging.getLogger(__name__)


def run(client: Any | None = None, now: datetime | None = None) -> int:
    """Back up, then judge the copied profile's rules and round trip: 1 if either fails.

    Judged after the copies are in R2, so a bad profile alerts with every copy safe.
    """
    _copied.clear()
    failed = JOB.run(client=client, now=now)
    if not _copied:
        return failed  # nothing was read (not configured, or the read failed)
    raw = _copied[0]
    found = kit.problems(
        raw, integrity.parse_profile, integrity.dump_profile, integrity.check_parsed_profile
    )
    if found:
        logger.error("integrity: FAIL %s", kit.IntegrityError(found))
        return 1
    logger.info("integrity: ok %s", store.PROFILE_BLOB)
    return failed


keys = JOB.keys
check_bucket = JOB.check_bucket
r2_client = JOB.r2_client
daily_key = JOB.daily_key
monthly_key = JOB.monthly_key
