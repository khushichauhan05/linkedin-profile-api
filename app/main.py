"""FastAPI application exposing the LinkedIn profile scraper as a JSON API."""
from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from .config import Settings, get_settings
from .linkedin_client import (
    AuthError,
    LinkedInClient,
    LinkedInError,
    ProfileNotFound,
    RateLimited,
)
from .parser import parse_profile_auto
from .schemas import ProfileResponse
from .urls import InvalidProfileURL, extract_public_id

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("api")

app = FastAPI(
    title="LinkedIn Profile API",
    description=(
        "Accepts a LinkedIn profile URL and returns the public profile as "
        "structured JSON, by talking to LinkedIn's private Voyager API with a "
        "backend session cookie."
    ),
    version="1.0.0",
)

# A single client is reused across requests (keeps the authenticated session
# and its cookies warm). Created lazily on first use.
_client: LinkedInClient | None = None


def get_client(settings: Settings = Depends(get_settings)) -> LinkedInClient:
    global _client
    if _client is None:
        _client = LinkedInClient(settings)
    return _client


def require_api_key(
    x_api_key: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    """Optional gate: if API_KEY is configured, callers must present it."""
    if settings.api_key and x_api_key != settings.api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key.")


@app.get("/", tags=["meta"])
def root():
    return {
        "service": "linkedin-profile-api",
        "usage": "GET /profile?url=<linkedin profile url>",
        "docs": "/docs",
    }


@app.get("/health", tags=["meta"])
def health(settings: Settings = Depends(get_settings)):
    client = get_client(settings)
    session_ok = False
    try:
        session_ok = client.health()
    except LinkedInError:
        session_ok = False
    return {
        "status": "ok",
        "linkedin_session": "valid" if session_ok else "invalid_or_unconfigured",
        "config": settings.masked(),
    }


@app.get(
    "/profile",
    response_model=ProfileResponse,
    tags=["profile"],
    dependencies=[Depends(require_api_key)],
)
def get_profile(
    url: str = Query(..., description="Full LinkedIn profile URL or public id."),
    settings: Settings = Depends(get_settings),
):
    # 1. Parse the URL.
    try:
        public_id = extract_public_id(url)
    except InvalidProfileURL as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    client = get_client(settings)

    # 2. Fetch from Voyager (classic profileView, with dash fallback on 410).
    try:
        raw = client.get_profile(public_id)
        skills_payload = client.get_skills(public_id)
        contact_payload = client.get_contact_info(public_id)
    except AuthError as exc:
        raise HTTPException(status_code=502, detail=f"LinkedIn auth error: {exc}")
    except ProfileNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RateLimited as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except LinkedInError as exc:
        raise HTTPException(status_code=502, detail=f"Upstream error: {exc}")

    # 3. Normalize into our schema (parser picks classic vs dash automatically).
    profile = parse_profile_auto(
        public_id, raw, skills_payload, contact_payload
    )
    return ProfileResponse(input_url=url, profile=profile)


@app.exception_handler(Exception)
async def unhandled(_, exc: Exception):  # pragma: no cover - safety net
    logger.exception("Unhandled error")
    return JSONResponse(
        status_code=500,
        content={"ok": False, "error": "internal_error", "detail": str(exc)},
    )
