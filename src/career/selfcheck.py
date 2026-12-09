"""`career selfcheck`: prove a job's container could do a real run, and do nothing.

Loads settings, resolves the jobs' secrets and reads both documents (and in the
backup job, lists the bucket), but writes, sends and calls nothing. Exits 1 on
any failure, never printing a value.
"""

from __future__ import annotations

from appkit import selfcheck as kit

# Required, but checked only in the job given a bucket, so a missing R2 key fails that job alone.
from appkit.backup import SECRETS as BACKUP_SECRETS

# Optional: a source, the LLM or the digest is skipped without its key, but each must resolve.
OPTIONAL_SECRETS = (
    "SERPAPI-API-KEY",
    "REED-API-KEY",
    "DEEPSEEK-API-KEY",
    "RESEND-API-KEY",
    "DIGEST-TO",
)

__all__ = ["BACKUP_SECRETS", "OPTIONAL_SECRETS", "checks", "run"]


def checks() -> list[kit.Check]:
    from . import backup, integrity, store
    from .settings import optional_secret, settings

    return [
        ("settings", settings),
        *kit.optional_secret_checks(OPTIONAL_SECRETS, optional_secret),
        ("storage: profile", store.load_profile),
        ("storage: jobs", store.load_jobs),
        # The round trip only: one old rule violation would otherwise block every release.
        *kit.integrity_checks(
            store.PROFILE_BLOB,
            store.load_profile_raw,
            integrity.parse_profile,
            integrity.dump_profile,
        ),
        *kit.backup_checks(backup.JOB),
    ]


def run() -> int:
    return kit.run(checks())
