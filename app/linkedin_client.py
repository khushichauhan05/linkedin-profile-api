"""Reverse-engineered LinkedIn Voyager API client.

LinkedIn's own web app (linkedin.com) talks to a private JSON API served under
`https://www.linkedin.com/voyager/api/...`. This module speaks that same API
directly, authenticating with a member's session cookies instead of using any
official/partner API.

Auth model (observed from the web client):
  * Cookie `li_at`  -> the logged-in session token.
  * Cookie `JSESSIONID` (a value like "ajax:1234567890") -> also echoed back in
    the `csrf-token` request header. Voyager rejects requests whose csrf-token
    header does not match the JSESSIONID cookie.
  * Header `x-restli-protocol-version: 2.0.0` -> selects the Rest.li 2.0 wire
    format used by the modern endpoints.

Nothing here is hardcoded: the cookies come from configuration/environment.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import requests

from .config import Settings

logger = logging.getLogger("linkedin_client")

VOYAGER_BASE = "https://www.linkedin.com/voyager/api"
LINKEDIN_BASE = "https://www.linkedin.com"


class LinkedInError(Exception):
    """Base class for client errors."""


class AuthError(LinkedInError):
    """Raised when LinkedIn rejects our session (expired/invalid cookie, or a
    checkpoint/challenge was triggered)."""


class ProfileNotFound(LinkedInError):
    """Raised when the requested profile could not be retrieved."""


class RateLimited(LinkedInError):
    """Raised when LinkedIn throttles us (HTTP 429)."""


class LinkedInClient:
    """Thin, dependency-light Voyager client backed by a single requests.Session."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": settings.user_agent,
                # Plain JSON keeps the classic nested profileView shape
                # (positionView / educationView / ...) which is simplest to parse.
                "Accept": "application/json",
                "Accept-Language": "en-US,en;q=0.9",
                "x-restli-protocol-version": "2.0.0",
                "x-li-lang": "en_US",
            }
        )
        self._authenticated = False

    # ------------------------------------------------------------------ auth
    def authenticate(self) -> None:
        """Install session cookies and make sure we have a valid CSRF token.

        If JSESSIONID was not supplied, we fetch one from the LinkedIn homepage
        (LinkedIn sets it on any GET), then pair it with the provided li_at.
        """
        li_at = self.settings.linkedin_li_at
        if not li_at:
            raise AuthError(
                "LINKEDIN_LI_AT is not configured. Set it in the environment "
                "(see README > Setup)."
            )

        jsessionid = self.settings.linkedin_jsessionid.strip('"')
        if not jsessionid:
            jsessionid = self._bootstrap_jsessionid()

        self.session.cookies.set("li_at", li_at, domain=".linkedin.com")
        self.session.cookies.set(
            "JSESSIONID", f'"{jsessionid}"', domain=".linkedin.com"
        )
        # Voyager verifies this header equals the JSESSIONID cookie value.
        self.session.headers["csrf-token"] = jsessionid
        self._authenticated = True

    def _bootstrap_jsessionid(self) -> str:
        resp = self.session.get(
            LINKEDIN_BASE, timeout=self.settings.request_timeout
        )
        jsession = resp.cookies.get("JSESSIONID")
        if not jsession:
            # Some responses set it on the shared jar rather than resp.cookies.
            jsession = self.session.cookies.get("JSESSIONID")
        if not jsession:
            raise AuthError(
                "Could not bootstrap a JSESSIONID from LinkedIn. Provide "
                "LINKEDIN_JSESSIONID explicitly."
            )
        return jsession.strip('"')

    # --------------------------------------------------------------- fetching
    def _get(self, path: str, **params: Any) -> dict:
        if not self._authenticated:
            self.authenticate()

        url = f"{VOYAGER_BASE}{path}"
        resp = self.session.get(
            url, params=params or None, timeout=self.settings.request_timeout
        )

        if resp.status_code in (401, 403):
            raise AuthError(
                "LinkedIn rejected the session (HTTP %s). The li_at cookie is "
                "likely expired/invalid, or a security checkpoint was hit. "
                "Refresh the cookie." % resp.status_code
            )
        if resp.status_code == 404:
            raise ProfileNotFound("Profile not found (HTTP 404).")
        if resp.status_code == 429:
            raise RateLimited("LinkedIn rate limited the request (HTTP 429).")
        if resp.status_code >= 400:
            raise LinkedInError(
                f"Voyager request failed: HTTP {resp.status_code} for {path}"
            )

        try:
            return resp.json()
        except ValueError as exc:  # pragma: no cover - defensive
            raise LinkedInError("Voyager returned a non-JSON response.") from exc

    # ---------------------------------------------------------------- profile
    def get_profile_view(self, public_id: str) -> dict:
        """The classic aggregate endpoint: returns the profile plus nested
        positionView / educationView / skillView / etc. in one call."""
        return self._get(f"/identity/profiles/{public_id}/profileView")

    def get_contact_info(self, public_id: str) -> Optional[dict]:
        try:
            return self._get(f"/identity/profiles/{public_id}/profileContactInfo")
        except LinkedInError:
            logger.warning("contact info unavailable for %s", public_id)
            return None

    def get_skills(self, public_id: str) -> Optional[dict]:
        try:
            return self._get(
                f"/identity/profiles/{public_id}/skills",
                count=100,
                start=0,
            )
        except LinkedInError:
            logger.warning("skills endpoint unavailable for %s", public_id)
            return None

    def health(self) -> bool:
        """Cheap authenticated call used by the /health endpoint to confirm the
        session still works."""
        try:
            self._get("/me")
            return True
        except LinkedInError:
            return False
