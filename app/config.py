"""Application configuration loaded from environment variables.

Secrets (LinkedIn cookies, API key) are NEVER hardcoded. They are read from the
environment at runtime. Locally you can put them in a `.env` file (git-ignored).
In production set them as the host's secret environment variables.
"""
from functools import lru_cache
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- LinkedIn session credentials (backend, kept out of the repo) ---
    # li_at is the primary session cookie of a logged-in LinkedIn account.
    # Optional if LINKEDIN_EMAIL/PASSWORD are set (the app can log in itself).
    linkedin_li_at: str = ""
    # JSESSIONID is used both as a cookie and as the CSRF token for Voyager.
    # If left blank we bootstrap a fresh one automatically on startup.
    linkedin_jsessionid: str = ""

    # --- Optional account login (enables self-healing sessions) ---
    # If set, the app logs in with these to mint a fresh li_at automatically
    # whenever the current session is missing or rejected (expired cookie).
    # This is what keeps the deployed API working without manual cookie edits.
    linkedin_email: str = ""
    linkedin_password: str = ""

    # --- Optional simple auth for OUR api so it isn't wide open ---
    # If set, callers must send `X-API-Key: <value>`. If blank, the API is open.
    api_key: str = ""

    # --- Optional outbound proxy for LinkedIn traffic ---
    # LinkedIn blocks logins/sessions from datacenter IPs (cloud hosts return
    # 403 challenges). Route requests through a RESIDENTIAL proxy so LinkedIn
    # sees a normal IP. Format: http://user:pass@host:port  (blank = direct).
    proxy_url: str = ""

    # --- HTTP client tuning ---
    request_timeout: int = 20
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    )

    def masked(self) -> dict:
        """Config summary safe to log / expose (no secret values)."""
        def mask(v: Optional[str]) -> str:
            if not v:
                return "<not set>"
            return f"set ({len(v)} chars)"

        return {
            "linkedin_li_at": mask(self.linkedin_li_at),
            "linkedin_jsessionid": mask(self.linkedin_jsessionid),
            "linkedin_email": mask(self.linkedin_email),
            "linkedin_password": mask(self.linkedin_password),
            "api_key": mask(self.api_key),
            "proxy_url": mask(self.proxy_url),
            "request_timeout": self.request_timeout,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
