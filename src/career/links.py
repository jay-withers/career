"""Which links in stored or third-party data are safe to follow."""

from __future__ import annotations

import re

# A website's address, with or without its https://: a host, then a port or path.
_SITE = re.compile(r"(https?://)?(\w[\w-]*(?:\.\w[\w-]*)*)\.?(:\d+)?([/?#]|$)", re.IGNORECASE)


def web_link(stored: object) -> str:
    """Where a link goes, or "" if that isn't a website. Never any other scheme:
    `javascript:` would run in the app's own page. A template filter."""
    link = str(stored or "").strip().removeprefix("//")
    site = _SITE.match(link)
    if site is None:
        return ""
    if site[1]:
        return link
    # Without a scheme, one word is more likely a note than a host.
    return f"https://{link}" if "." in site[2] else ""
