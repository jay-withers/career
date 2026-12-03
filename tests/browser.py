"""A browser without JavaScript, for testing what a form really posts.

`press` sends only the fields of the form its button is in, as a browser does,
so a value typed in another form on the page is lost here too. `tests/e2e/`
drives the real thing; this is fast enough to cover every refusal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser

from fastapi.testclient import TestClient


@dataclass
class Form:
    action: str
    fields: dict[str, str] = field(default_factory=dict)
    placeholders: dict[str, str] = field(default_factory=dict)
    # (label, name, value): the label is the button's text or aria-label.
    buttons: list[tuple[str, str, str]] = field(default_factory=list)


class _Forms(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.forms: list[Form] = []
        self._form: Form | None = None
        self._text: list[str] | None = None
        self._open: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "form":
            self._form = Form(a["action"])
            self.forms.append(self._form)
        elif self._form is None:
            return
        elif tag == "input" and "name" in a:
            self._form.fields[a["name"]] = a.get("value", "")
            self._form.placeholders[a.get("placeholder", "")] = a["name"]
        elif tag == "select":
            self._open = a
        elif tag == "option" and ("selected" in a or self._open["name"] not in self._form.fields):
            self._form.fields[self._open["name"]] = a["value"]
        elif tag in ("textarea", "button"):
            self._open, self._text = a, []

    def handle_data(self, data: str) -> None:
        if self._text is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._form = None
        elif tag in ("textarea", "button") and self._text is not None and self._form is not None:
            text = "".join(self._text)
            if tag == "textarea":
                self._form.fields[self._open["name"]] = text
            else:
                label = self._open.get("aria-label") or text.strip()
                self._form.buttons.append(
                    (label, self._open.get("name", ""), self._open.get("value", ""))
                )
            self._text = None


class Browser:
    """One tab. Open another on the same client for a second, stale one."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.response = client.get("/healthz")

    def open(self, path: str) -> Browser:
        self.response = self.client.get(path, headers={"Accept": "text/html"})
        return self

    @property
    def text(self) -> str:
        return self.response.text

    @property
    def forms(self) -> list[Form]:
        parser = _Forms()
        parser.feed(self.text)
        return parser.forms

    def form(self, button: str, **having: str) -> Form:
        """The first form with that button and those values in it."""
        return next(
            f
            for f in self.forms
            if any(label == button for label, _, _ in f.buttons)
            and having.items() <= f.fields.items()
        )

    def press(self, button: str, typed: dict[str, str] | None = None, **having: str) -> Browser:
        """Type into the page (by field name or placeholder), then press `button`."""
        form = self.form(button, **having)
        data = dict(form.fields)
        for name, value in (typed or {}).items():
            name = form.placeholders.get(name, name)
            if name in data:  # otherwise it was typed in another form: lost
                data[name] = value
        _, name, value = next(b for b in form.buttons if b[0] == button)
        if name:
            data[name] = value
        self.response = self.client.post(form.action, data=data, headers={"Accept": "text/html"})
        return self
