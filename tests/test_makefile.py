"""`make run` serves on PORT, so a second worktree's app can run beside the first (checked
with `make -n`, which prints the recipe without running it), and `make secrets` keeps a
token off the command line.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(shutil.which("make") is None, reason="needs make")


def _run_recipe(*args: str, port_env: str | None = None) -> str:
    # Drop what a parent `make test` passes down, so only these args count.
    env = {
        k: v for k, v in os.environ.items() if k not in {"PORT", "MAKEFLAGS", "MFLAGS", "MAKELEVEL"}
    }
    if port_env is not None:
        env["PORT"] = port_env
    result = subprocess.run(
        ["make", "-n", "run", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def test_run_serves_on_8000_by_default() -> None:
    assert '--port "8000"' in _run_recipe()


def test_run_serves_on_the_port_given() -> None:
    assert '--port "8123"' in _run_recipe("PORT=8123")


def test_run_serves_on_a_port_from_the_environment() -> None:
    assert '--port "8124"' in _run_recipe(port_env="8124")


def test_an_empty_port_falls_back_to_8000() -> None:
    assert '--port "8000"' in _run_recipe("PORT=")
    assert '--port "8000"' in _run_recipe(port_env="")


def test_deploy_gives_the_model_endpoint_to_all_but_the_backup_job(tmp_path) -> None:
    calls = tmp_path / "calls"
    for name, script in {
        "terraform": 'for last; do :; done; echo "tf-$last"',
        "az": f'echo "$*" >> "{calls}"',
    }.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/sh\n{script}\n")
        stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in {"MAKEFLAGS", "MFLAGS", "MAKELEVEL"}}
    env["PATH"] = f"{tmp_path}:{env['PATH']}"
    subprocess.run(
        ["make", "deploy", "IMAGE_TAG=v0.0.0"], cwd=ROOT, env=env, capture_output=True, check=True
    )
    given = {
        line.split("--name tf-")[1].split()[0]: "AI_ENDPOINT=tf-ai_endpoint" in line.split()
        for line in calls.read_text().splitlines()
    }
    assert given == {
        "container_app_name": True,
        "container_app_job_name": True,
        "digest_job_name": True,
        "backup_job_name": False,
    }


def test_secrets_reads_the_mcp_token_from_a_paste_and_stores_no_newline(tmp_path) -> None:
    """Not as an argument, which shell history would keep."""
    terraform = tmp_path / "terraform"
    terraform.write_text("#!/bin/sh\necho kv-test\n")
    terraform.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in {"MAKEFLAGS", "MFLAGS", "MAKELEVEL"}}
    env["PATH"] = f"{tmp_path}:{env['PATH']}"
    printed = subprocess.run(
        ["make", "secrets"],
        cwd=ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    (line,) = [line for line in printed.splitlines() if "MCP-TOKEN" in line]
    paste, _, store = line.partition(" | ")
    assert paste == 'printf %s "$(cat)"'
    assert store == (
        "az keyvault secret set --vault-name kv-test --name MCP-TOKEN --file /dev/stdin -o none"
    )
    piped = subprocess.run(["sh", "-c", paste], input=b"pasted-token\n", capture_output=True)
    assert piped.stdout == b"pasted-token"
