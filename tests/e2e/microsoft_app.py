"""The app with Microsoft sign-in set up, and a fake Microsoft: `microsoft_app.py <port>`."""

import os
import sys

from appkit import microsoftsignin
from fastapi import Request
from fastapi.responses import RedirectResponse

from career.api import deps
from career.api.main import app
from career.cli import main
from tests import fake_microsoft


@app.get("/fake-microsoft")
def approve(request: Request) -> RedirectResponse:
    return RedirectResponse(fake_microsoft.approve(str(request.url)), 302)


port = sys.argv[1]
os.environ.update(fake_microsoft.ENV)
os.environ["APP_URL"] = f"http://127.0.0.1:{port}"
microsoftsignin.AUTHORIZE_URL = f"http://127.0.0.1:{port}/fake-microsoft"
microsoftsignin.urlopen = fake_microsoft.urlopen  # type: ignore[assignment]
deps.sign_in_credential = fake_microsoft.Identity  # type: ignore[assignment]
# Importing the app has already read the settings.
fake_microsoft.forget_settings()
sys.exit(main(["serve", "--host", "127.0.0.1", "--port", port]))
