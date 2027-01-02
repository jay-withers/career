"""Browser tests: the real app under uvicorn, driven by Chromium.

They catch what only a browser sees, such as a CSP-blocked script. Skipped
locally without Chromium (`make e2e` installs it); CI fails rather than skips.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from appkit import testing
from playwright.sync_api import BrowserType, Page

PASSCODE = "e2e-passcode"
ROOT = Path(__file__).resolve().parents[2]

type Env = dict[str, str | None]


@pytest.fixture(scope="session")
def browser_type(browser_type: BrowserType) -> BrowserType:
    """pytest-playwright's, checked before its `browser` fixture launches."""
    testing.require_browser(browser_type)
    return browser_type


@pytest.fixture(scope="session")
def server_env(browser_type: BrowserType, tmp_path_factory: pytest.TempPathFactory) -> Env:
    """A freshly seeded profile and jobs, and nothing that would call out."""
    data = tmp_path_factory.mktemp("e2e")
    env: Env = {
        "APP_PASSCODE": PASSCODE,
        "REQUIRE_PASSCODE": "true",
        "LOCAL_PROFILE_PATH": str(data / "profile.json"),
        "LOCAL_JOBS_PATH": str(data / "jobs.json"),
        # Set here: the server starts before `fake_secrets`. Empty, not removed,
        # or Settings would read a developer's `.env`.
        "PROFILE_CONTAINER_URL": "",
        "JOBS_CONTAINER_URL": "",
        # The job sources and the model: nothing a page view should reach.
        "SERPAPI_API_KEY": "",
        "REED_API_KEY": "",
        "AI_ENDPOINT": "",
        "KEY_VAULT_URI": "",
        "AZURE_CLIENT_ID": "",
        "MICROSOFT_CLIENT_ID": "",
        "APPLICATIONINSIGHTS_CONNECTION_STRING": "",
        "CSP_FORM_ACTION": "",
        "CONTAINER_APP_NAME": "",
        "SENTRY_DSN": "",
    }
    seeded = subprocess.run(
        [testing.console_script("career"), "seed", "--force"],
        env={k: v for k, v in {**os.environ, **env}.items() if v is not None},
        capture_output=True,
        text=True,
    )
    if seeded.returncode != 0:
        pytest.fail(f"career seed failed:\n{seeded.stdout}{seeded.stderr}", pytrace=False)
    return env


@pytest.fixture(scope="session")
def base_url(server_env: Env) -> Iterator[str]:
    """pytest-playwright's base URL."""
    career = testing.console_script("career")
    with testing.live_server(
        [career, "serve", "--host", "{host}", "--port", "{port}"], env=server_env
    ) as url:
        yield url


@pytest.fixture(scope="session")
def microsoft_url(server_env: Env) -> Iterator[str]:
    """The app again, with Microsoft sign-in set up."""
    argv = [sys.executable, "-m", "tests.e2e.microsoft_app", "{port}"]
    with testing.live_server(argv, env={**server_env, "PYTHONPATH": str(ROOT)}) as url:
        yield url


@pytest.fixture(autouse=True)
def console_errors(page: Page) -> Iterator[list[str]]:
    """Every journey ends with no console error: a CSP block is one."""
    errors = testing.watch_console(page)
    yield errors
    assert errors == [], errors


@pytest.fixture
def signed_in(page: Page) -> Page:
    testing.log_in(page, PASSCODE)
    return page
