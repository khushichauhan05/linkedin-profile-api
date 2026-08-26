"""Helpers for turning a LinkedIn profile URL into a public identifier."""
from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

_IN_RE = re.compile(r"/in/([^/?#]+)")


class InvalidProfileURL(ValueError):
    pass


def extract_public_id(url: str) -> str:
    """Extract the vanity/public id from a LinkedIn profile URL.

    Accepts forms like:
      https://www.linkedin.com/in/khushi-chauhan/
      https://linkedin.com/in/khushi-chauhan
      http://in.linkedin.com/in/khushi-chauhan/en
      linkedin.com/in/khushi-chauhan
      or even a bare public id: "khushi-chauhan"
    """
    if not url or not url.strip():
        raise InvalidProfileURL("Empty URL.")

    raw = url.strip()

    # Bare public id (no slashes, not a domain).
    if "/" not in raw and "." not in raw:
        return unquote(raw)

    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urlparse(candidate)

    host = parsed.netloc.lower()
    if "linkedin.com" not in host:
        raise InvalidProfileURL(
            "URL does not look like a linkedin.com profile URL."
        )

    match = _IN_RE.search(parsed.path)
    if not match:
        raise InvalidProfileURL(
            "Could not find an '/in/<public-id>' segment in the URL."
        )
    return unquote(match.group(1))
