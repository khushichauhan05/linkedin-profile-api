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

Two auth modes are supported (see ``authenticate``):
  * Cookie mode — a ready ``li_at`` cookie is supplied directly.
  * Login mode  — an account email+password are supplied; the client posts them
    to LinkedIn's own ``/uas/authenticate`` JSON endpoint (the same call the web
    login makes) to mint a fresh ``li_at``. When both are configured, the cookie
    is used first and login is the automatic fallback if the session is rejected
    (a 401/403), making the deployed session self-healing.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import requests

from .config import Settings

logger = logging.getLogger("linkedin_client")

VOYAGER_BASE = "https://www.linkedin.com/voyager/api"
LINKEDIN_BASE = "https://www.linkedin.com"
# The same JSON login endpoint linkedin.com itself posts credentials to.
AUTH_URL = f"{LINKEDIN_BASE}/uas/authenticate"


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
        # Route all LinkedIn traffic through a residential proxy when configured,
        # so requests don't originate from a datacenter IP (which LinkedIn 403s).
        if settings.proxy_url:
            self.session.proxies.update(
                {"http": settings.proxy_url, "https": settings.proxy_url}
            )
            logger.info("Outbound LinkedIn traffic routed through configured proxy.")
        self._authenticated = False

    # ------------------------------------------------------------------ auth
    def _has_credentials(self) -> bool:
        """True if email+password are configured (enables self-healing login)."""
        return bool(self.settings.linkedin_email and self.settings.linkedin_password)

    def authenticate(self) -> None:
        """Establish a working session.

        Two auth paths, tried in order of cost:
          1. Cookie path  — if LINKEDIN_LI_AT is set, install it directly.
          2. Login path   — otherwise, if email+password are configured, log in
             to mint a fresh li_at (see ``_login``).
        """
        li_at = self.settings.linkedin_li_at
        if li_at:
            self._install_cookie_session(li_at)
        elif self._has_credentials():
            self._login()
        else:
            raise AuthError(
                "No LinkedIn credentials configured. Set LINKEDIN_LI_AT, or "
                "LINKEDIN_EMAIL + LINKEDIN_PASSWORD (see README > Setup)."
            )
        self._authenticated = True

    def _cookie_value(self, name: str) -> Optional[str]:
        """Read a cookie by name without raising when duplicates exist.

        LinkedIn can set the same cookie (notably ``JSESSIONID``) on more than
        one domain/path, and ``RequestsCookieJar.get`` raises CookieConflictError
        in that case. We iterate and return the last match.
        """
        value = None
        for cookie in self.session.cookies:
            if cookie.name == name:
                value = cookie.value
        return value

    def _install_cookie_session(self, li_at: str) -> None:
        """Cookie path: pair a provided li_at with a JSESSIONID + CSRF token."""
        jsessionid = self.settings.linkedin_jsessionid.strip('"')
        if not jsessionid:
            jsessionid = self._bootstrap_jsessionid()

        # Start from a clean jar so we never end up with duplicate JSESSIONIDs
        # (which would later break cookie reads with a CookieConflictError).
        self.session.cookies.clear()
        self.session.cookies.set("li_at", li_at, domain=".linkedin.com")
        self.session.cookies.set(
            "JSESSIONID", f'"{jsessionid}"', domain=".linkedin.com"
        )
        # Voyager verifies this header equals the JSESSIONID cookie value.
        self.session.headers["csrf-token"] = jsessionid

    def _login(self) -> None:
        """Login path: reverse-engineered username/password auth.

        Mirrors what the website does: (1) GET the auth endpoint to receive a
        fresh JSESSIONID (which doubles as the CSRF token), then (2) POST the
        credentials to the same endpoint. On success LinkedIn sets the ``li_at``
        cookie on our jar and returns ``{"login_result": "PASS"}``.
        """
        if not self._has_credentials():
            raise AuthError(
                "Cannot log in: LINKEDIN_EMAIL / LINKEDIN_PASSWORD are not set."
            )

        # (1) Bootstrap a guest JSESSIONID. The homepage reliably sets one
        # (the /uas/authenticate GET does not always). Start clean so we end up
        # with exactly one JSESSIONID.
        self.session.cookies.clear()
        self.session.get(
            LINKEDIN_BASE,
            timeout=self.settings.request_timeout,
            allow_redirects=True,
        )
        jsessionid = (self._cookie_value("JSESSIONID") or "").strip('"')
        if not jsessionid:
            # Fallback: try the auth endpoint too.
            self.session.get(
                AUTH_URL,
                timeout=self.settings.request_timeout,
                allow_redirects=True,
            )
            jsessionid = (self._cookie_value("JSESSIONID") or "").strip('"')
        if not jsessionid:
            raise AuthError("Login bootstrap failed: LinkedIn set no JSESSIONID.")

        # (2) Post credentials to the same endpoint the web login uses.
        resp = self.session.post(
            AUTH_URL,
            data={
                "session_key": self.settings.linkedin_email,
                "session_password": self.settings.linkedin_password,
                "JSESSIONID": jsessionid,
            },
            headers={
                "csrf-token": jsessionid,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=self.settings.request_timeout,
        )
        if resp.status_code == 429:
            raise RateLimited("LinkedIn rate limited the login (HTTP 429).")

        try:
            result = resp.json().get("login_result")
        except ValueError:
            raise AuthError(
                "Login returned a non-JSON response (HTTP %s), which usually "
                "means a security challenge page (CAPTCHA / verification). "
                "Provide a fresh LINKEDIN_LI_AT instead." % resp.status_code
            )

        if result != "PASS":
            raise AuthError(
                f"LinkedIn login was not accepted (login_result={result!r}). "
                "This is typically a security challenge (2FA / CAPTCHA / email "
                "verification) — common from datacenter IPs — or bad credentials. "
                "As a fallback, set a fresh LINKEDIN_LI_AT cookie."
            )
        if not self._cookie_value("li_at"):
            raise AuthError("Login reported PASS but no li_at cookie was issued.")

        # Re-sync the CSRF header to the (possibly rotated) JSESSIONID.
        new_j = (self._cookie_value("JSESSIONID") or jsessionid).strip('"')
        self.session.headers["csrf-token"] = new_j
        logger.info("Authenticated via username/password; fresh li_at acquired.")

    def _bootstrap_jsessionid(self) -> str:
        resp = self.session.get(
            LINKEDIN_BASE,
            timeout=self.settings.request_timeout,
            allow_redirects=False,
        )
        jsession = resp.cookies.get("JSESSIONID")
        if not jsession:
            # Some responses set it on the shared jar rather than resp.cookies.
            jsession = self._cookie_value("JSESSIONID")
        if not jsession:
            raise AuthError(
                "Could not bootstrap a JSESSIONID from LinkedIn. Provide "
                "LINKEDIN_JSESSIONID explicitly."
            )
        return jsession.strip('"')

    # --------------------------------------------------------------- fetching
    def _get(self, path: str, _allow_reauth: bool = True, **params: Any) -> dict:
        if not self._authenticated:
            self.authenticate()

        url = f"{VOYAGER_BASE}{path}"
        # Do NOT follow redirects: a rejected session makes LinkedIn 302 to the
        # login/authwall, which itself redirects, producing an endless loop
        # (requests raises TooManyRedirects). We treat any 3xx as "session
        # rejected" and handle it like a 401 instead.
        resp = self.session.get(
            url,
            params=params or None,
            timeout=self.settings.request_timeout,
            allow_redirects=False,
        )

        session_rejected = resp.status_code in (401, 403) or resp.is_redirect
        if session_rejected:
            # Self-heal: the session expired/was rejected. If we have account
            # credentials, mint a fresh li_at via login and retry the call once.
            if _allow_reauth and self._has_credentials():
                logger.info(
                    "Session rejected (HTTP %s); re-authenticating via login.",
                    resp.status_code,
                )
                self._authenticated = False
                self._login()
                self._authenticated = True
                return self._get(path, _allow_reauth=False, **params)
            raise AuthError(
                "LinkedIn rejected the session (HTTP %s%s). The li_at cookie is "
                "likely expired/invalid, or a security checkpoint was hit. "
                "Set LINKEDIN_EMAIL/PASSWORD for auto-refresh, or supply a fresh "
                "LINKEDIN_LI_AT."
                % (resp.status_code, ", redirected to login" if resp.is_redirect else "")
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
        session still works. Never raises — /health must not 500."""
        try:
            self._get("/me")
            return True
        except Exception as exc:  # noqa: BLE001 - health must always answer
            logger.info("health check failed: %s", exc)
            return False
