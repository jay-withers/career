"""`make run` serves on PORT, so a second worktree's app can run beside the first (checked
with `make -n`, which prints the recipe without running it), `make secrets` keeps a token off
the command line, and `make deploy` and the Microsoft set-up run against a stubbed Azure.
"""

from __future__ import annotations

import json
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


def test_run_is_reachable_only_from_this_machine_unless_asked() -> None:
    """Its passcode is public, and after a restore the data is real."""
    assert '--host "127.0.0.1"' in _run_recipe()
    assert '--host "0.0.0.0"' in _run_recipe("BIND=0.0.0.0")


def test_run_never_opens_the_live_data() -> None:
    """Whatever `.env` says: after a restore, edits must stay on this machine."""
    assert "PROFILE_CONTAINER_URL= JOBS_CONTAINER_URL= " in _run_recipe()


def test_run_serves_on_the_port_given() -> None:
    assert '--port "8123"' in _run_recipe("PORT=8123")


def test_run_serves_on_a_port_from_the_environment() -> None:
    assert '--port "8124"' in _run_recipe(port_env="8124")


def test_an_empty_port_falls_back_to_8000() -> None:
    assert '--port "8000"' in _run_recipe("PORT=")
    assert '--port "8000"' in _run_recipe(port_env="")


def _deploy(
    tmp_path: pathlib.Path, *, ai_endpoint: str = 'echo "tf-$last"'
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run `make deploy` against stubs, returning the result and each `az` call."""
    calls = tmp_path / "calls"
    calls.touch()
    for name, script in {
        "terraform": f"for last; do :; done; case $last in ai_endpoint) {ai_endpoint};; "
        '*) echo "tf-$last";; esac',
        "az": f'echo "$*" >> "{calls}"',
    }.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/sh\n{script}\n")
        stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in {"MAKEFLAGS", "MFLAGS", "MAKELEVEL"}}
    env["PATH"] = f"{tmp_path}:{env['PATH']}"
    result = subprocess.run(
        ["make", "deploy", "IMAGE_TAG=v0.0.0"], cwd=ROOT, env=env, capture_output=True, text=True
    )
    return result, calls.read_text().splitlines()


def test_deploy_gives_the_model_endpoint_to_all_but_the_backup_job(tmp_path) -> None:
    result, calls = _deploy(tmp_path)
    assert result.returncode == 0, result.stderr
    given = {
        line.split("--name tf-")[1].split()[0]: "AI_ENDPOINT=tf-ai_endpoint" in line.split()
        for line in calls
    }
    assert given == {
        "container_app_name": True,
        "container_app_job_name": True,
        "digest_job_name": True,
        "backup_job_name": False,
    }


@pytest.mark.parametrize("ai_endpoint", ["exit 1", "true", "echo tf-partial; exit 1"])
def test_deploy_stops_before_touching_azure_without_the_model_endpoint(
    tmp_path, ai_endpoint: str
) -> None:
    result, calls = _deploy(tmp_path, ai_endpoint=ai_endpoint)
    assert result.returncode != 0
    assert "error: can't read ai_endpoint" in result.stderr
    assert calls == []


@pytest.mark.parametrize("name", ["MCP-TOKEN", "SENTRY-DSN"])
def test_secrets_reads_a_secret_from_a_paste_and_stores_no_newline(
    tmp_path: pathlib.Path, name: str
) -> None:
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
    (line,) = [line for line in printed.splitlines() if name in line]
    paste, _, store = line.partition(" | ")
    assert paste == 'printf %s "$(cat)"'
    assert store == (
        f"az keyvault secret set --vault-name kv-test --name {name} --file /dev/stdin -o none"
    )
    piped = subprocess.run(["sh", "-c", paste], input=b"pasted-token\n", capture_output=True)
    assert piped.stdout == b"pasted-token"


# --- make deploy ----------------------------------------------------------------

TENANT = "11111111-aaaa-4aaa-8aaa-111111111111"
PRINCIPAL = "22222222-bbbb-4bbb-8bbb-222222222222"
OUTPUTS = {
    name: f"the-{name}"
    for name in (
        "resource_group_name",
        "container_app_name",
        "container_app_job_name",
        "digest_job_name",
        "backup_job_name",
        "profile_container_url",
        "jobs_container_url",
        "backup_bucket",
        "backup_r2_endpoint",
        "backup_age_recipient",
        "microsoft_client_id",
        "microsoft_allowed_object_ids",
        "microsoft_sign_in_key_secret",
        "ai_endpoint",
    )
} | {
    "app_url": "https://career.example.com",
    "microsoft_tenant_id": TENANT,
    "identity_principal_id": PRINCIPAL,
}


class Azure:
    """`terraform` and `az` on the PATH: one answers from `outputs`, the other notes its calls."""

    def __init__(self, root: pathlib.Path) -> None:
        self.root = root
        self.outputs = root / "outputs"
        self.outputs.mkdir()
        for name, value in OUTPUTS.items():
            (self.outputs / name).write_text(value)
        self._stub("terraform", f'[ "$2" != output ] || cat "{self.outputs}/$4"')
        self._stub(
            "az",
            f"""printf '%s\\0' "$@" >> "{root}/calls"; printf '\\n\\0' >> "{root}/calls"
case "$1 $2 $3" in
  "account show --query") echo "${{AZ_TENANT:-{TENANT}}}" ;;
  "ad app create") echo the-app ;;
  "ad sp create") echo the-sp ;;
  "ad signed-in-user show") echo the-owner ;;
esac""",
        )

    def _stub(self, name: str, script: str) -> None:
        path = self.root / name
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    @property
    def calls(self) -> list[list[str]]:
        noted = self.root / "calls"
        if not noted.exists():
            return []
        return [call.split("\0")[:-1] for call in noted.read_text().split("\n\0")[:-1]]

    def run(self, *command: str, **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k not in {"MAKEFLAGS", "MFLAGS", "MAKELEVEL"}}
        env |= {"PATH": f"{self.root}:{env['PATH']}", **extra}
        return subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)

    def deploy(self) -> subprocess.CompletedProcess[str]:
        return self.run("make", "deploy", "IMAGE_TAG=v9.9.9")


@pytest.fixture
def azure(tmp_path: pathlib.Path) -> Azure:
    return Azure(tmp_path)


def test_deploy_tells_the_app_alone_about_microsoft(azure: Azure) -> None:
    result = azure.deploy()
    assert result.returncode == 0, result.stderr
    app, *jobs = azure.calls
    assert app[:2] == ["containerapp", "update"]
    assert {
        "IMAGE_TAG=v9.9.9",
        "PROFILE_CONTAINER_URL=the-profile_container_url",
        "JOBS_CONTAINER_URL=the-jobs_container_url",
        "APP_URL=https://career.example.com",
        "MICROSOFT_CLIENT_ID=the-microsoft_client_id",
        f"MICROSOFT_TENANT_ID={TENANT}",
        "MICROSOFT_ALLOWED_OBJECT_IDS=the-microsoft_allowed_object_ids",
        "MICROSOFT_SIGN_IN_KEY=secretref:the-microsoft_sign_in_key_secret",
    } <= set(app)
    assert [job[:3] for job in jobs] == [["containerapp", "job", "update"]] * 3
    assert not any("MICROSOFT" in argument for job in jobs for argument in job)


def test_deploy_keeps_the_object_ids_out_of_its_public_log(azure: Azure) -> None:
    result = azure.deploy()
    assert OUTPUTS["microsoft_allowed_object_ids"] not in result.stdout + result.stderr
    # az prints the whole app otherwise, its environment included.
    app = azure.calls[0]
    assert app[app.index("--output") + 1] == "none"


def test_deploy_goes_ahead_without_a_microsoft_client_id(azure: Azure) -> None:
    (azure.outputs / "microsoft_client_id").write_text("")
    assert azure.deploy().returncode == 0
    # Set, not left out, or turning it off would leave the old one in place.
    assert "MICROSOFT_CLIENT_ID=" in azure.calls[0]


@pytest.mark.parametrize("state", ["empty", "missing"])
@pytest.mark.parametrize(
    "name",
    [
        "resource_group_name",
        "container_app_name",
        "profile_container_url",
        "jobs_container_url",
        "app_url",
        "microsoft_tenant_id",
        "microsoft_allowed_object_ids",
        "microsoft_sign_in_key_secret",
        "ai_endpoint",
    ],
)
def test_deploy_stops_before_touching_the_app_without_a_required_output(
    azure: Azure, name: str, state: str
) -> None:
    output = azure.outputs / name
    output.unlink() if state == "missing" else output.write_text("")
    result = azure.deploy()
    assert result.returncode != 0
    assert name in result.stderr
    assert azure.calls == []


def test_deploy_stops_when_the_client_id_cannot_be_read(azure: Azure) -> None:
    (azure.outputs / "microsoft_client_id").unlink()
    assert azure.deploy().returncode != 0
    assert azure.calls == []


# --- make microsoft-sign-in -----------------------------------------------------


def test_microsoft_sign_in_prints_the_set_up_and_runs_none_of_it(azure: Azure) -> None:
    printed = azure.run("make", "microsoft-sign-in")
    assert printed.returncode == 0, printed.stderr
    assert azure.calls == []
    assert "terraform/environments/dev.tfvars" in printed.stderr


def test_the_printed_commands_do_the_set_up(azure: Azure) -> None:
    done = azure.run("bash", "-c", azure.run("make", "microsoft-sign-in").stdout)
    assert (done.returncode, done.stdout) == (0, 'microsoft_client_id = "the-app"\n')
    calls = {" ".join(call[:3]): call for call in azure.calls}

    def option(command: str, name: str) -> str:
        return calls[command][calls[command].index(name) + 1]

    callback = "https://career.example.com/login/microsoft/callback"
    assert option("ad app create", "--web-redirect-uris") == callback
    assert option("ad app create", "--sign-in-audience") == "AzureADMyOrg"
    assert option("ad sp create", "--id") == "the-app"
    assert json.loads(option("rest --method patch", "--body")) == {
        "appRoleAssignmentRequired": True
    }
    assert json.loads(option("rest --method post", "--body")) == {
        "principalId": "the-owner",
        "resourceId": "the-sp",
        "appRoleId": "00000000-0000-0000-0000-000000000000",
    }
    trusted = json.loads(option("ad app federated-credential", "--parameters"))
    assert trusted["issuer"] == f"https://login.microsoftonline.com/{TENANT}/v2.0"
    assert trusted["subject"] == PRINCIPAL
    assert trusted["audiences"] == ["api://AzureADTokenExchange"]


def test_the_printed_commands_stop_in_another_tenant(azure: Azure) -> None:
    printed = azure.run("make", "microsoft-sign-in").stdout
    stopped = azure.run("bash", "-c", printed, AZ_TENANT="99999999-9999-4999-8999-999999999999")
    assert "stopped" in stopped.stderr
    assert len(azure.calls) == 1


@pytest.mark.parametrize("bad", ["", "';id;'", "http://career.example.com"])
def test_nothing_is_printed_for_a_url_that_could_break_out_of_the_commands(
    azure: Azure, bad: str
) -> None:
    (azure.outputs / "app_url").write_text(bad)
    printed = azure.run("make", "microsoft-sign-in")
    assert printed.returncode != 0
    assert printed.stdout == ""
