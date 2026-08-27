"""Translate raw Voyager `profileView` payloads into our clean public schema.

Everything here is defensive: LinkedIn's payloads vary between accounts, locales
and profile completeness, so every field access tolerates missing data.
"""
from __future__ import annotations

from typing import Any, Optional

from .schemas import (
    Certification,
    DateRange,
    Education,
    Experience,
    Language,
    Profile,
    ProfileImages,
)


def _fmt_date(node: Optional[dict]) -> Optional[str]:
    """{'month': 6, 'year': 2021} -> '2021-06'; {'year': 2021} -> '2021'."""
    if not node:
        return None
    year = node.get("year")
    month = node.get("month")
    if year and month:
        return f"{year:04d}-{month:02d}"
    if year:
        return f"{year:04d}"
    return None


def _date_range(time_period: Optional[dict]) -> DateRange:
    if not time_period:
        return DateRange()
    return DateRange(
        start=_fmt_date(time_period.get("startDate")),
        end=_fmt_date(time_period.get("endDate")),
    )


def _vector_image_url(image_node: Optional[dict]) -> Optional[str]:
    """Reconstruct a full image URL from LinkedIn's VectorImage representation.

    Shape: {'rootUrl': 'https://media.../', 'artifacts': [
        {'width': 100, 'fileIdentifyingUrlPathSegment': '100_100/...'} , ...]}
    We pick the largest artifact.
    """
    if not image_node:
        return None
    # Handle the com.linkedin.common.VectorImage wrapper if present.
    vector = image_node.get("com.linkedin.common.VectorImage", image_node)
    root = vector.get("rootUrl")
    artifacts = vector.get("artifacts") or []
    if not root or not artifacts:
        return None
    largest = max(artifacts, key=lambda a: a.get("width", 0))
    segment = largest.get("fileIdentifyingUrlPathSegment")
    if not segment:
        return None
    return f"{root}{segment}"


def _extract_images(profile_node: dict) -> ProfileImages:
    mini = profile_node.get("miniProfile") or {}
    picture = _vector_image_url(profile_node.get("picture")) or _vector_image_url(
        mini.get("picture")
    )
    background = _vector_image_url(
        profile_node.get("backgroundImage")
    ) or _vector_image_url(mini.get("backgroundImage"))
    return ProfileImages(profile_picture=picture, background_image=background)


def _experiences(profile_view: dict) -> list[Experience]:
    out: list[Experience] = []
    for el in (profile_view.get("positionView") or {}).get("elements", []) or []:
        company_urn = el.get("companyUrn") or ""
        company_id = company_urn.split(":")[-1] if company_urn else None
        out.append(
            Experience(
                title=el.get("title"),
                company=el.get("companyName"),
                company_linkedin_url=(
                    f"https://www.linkedin.com/company/{company_id}"
                    if company_id and company_id.isdigit()
                    else None
                ),
                employment_type=el.get("employmentType", {}).get("name")
                if isinstance(el.get("employmentType"), dict)
                else el.get("employmentType"),
                location=el.get("locationName") or el.get("geoLocationName"),
                description=el.get("description"),
                date_range=_date_range(el.get("timePeriod")),
            )
        )
    return out


def _education(profile_view: dict) -> list[Education]:
    out: list[Education] = []
    for el in (profile_view.get("educationView") or {}).get("elements", []) or []:
        out.append(
            Education(
                school=el.get("schoolName"),
                degree=el.get("degreeName"),
                field_of_study=el.get("fieldOfStudy"),
                description=el.get("description"),
                date_range=_date_range(el.get("timePeriod")),
            )
        )
    return out


def _certifications(profile_view: dict) -> list[Certification]:
    out: list[Certification] = []
    for el in (profile_view.get("certificationView") or {}).get("elements", []) or []:
        out.append(
            Certification(
                name=el.get("name"),
                authority=el.get("authority"),
                license_number=el.get("licenseNumber"),
                url=el.get("url"),
                date_range=_date_range(el.get("timePeriod")),
            )
        )
    return out


def _languages(profile_view: dict) -> list[Language]:
    out: list[Language] = []
    for el in (profile_view.get("languageView") or {}).get("elements", []) or []:
        prof = el.get("proficiency")
        out.append(Language(name=el.get("name"), proficiency=prof))
    return out


def _skills_from_view(profile_view: dict) -> list[str]:
    return [
        el.get("name")
        for el in (profile_view.get("skillView") or {}).get("elements", []) or []
        if el.get("name")
    ]


# ---------------------------------------------------------------------------
# Modern "dash" profile format
#
# LinkedIn deprecated the classic `profileView` endpoint (HTTP 410) in favour of
# the Voyager *dash* API, which returns a normalized store: a top-level
# `included` array of typed entities (Profile, Position, Education, Skill, ...),
# each tagged with a `$type` like
# `com.linkedin.voyager.dash.identity.profile.Position`.
#
# We parse it by scanning `included` for entities whose `$type` ends in a known
# suffix — robust to the exact decoration/recipe LinkedIn serves.
# ---------------------------------------------------------------------------


def _dash_fmt_date(node: Optional[dict]) -> Optional[str]:
    """dash dates are {'year': 2021, 'month': 6, 'day': 1} (day optional)."""
    if not node:
        return None
    year, month = node.get("year"), node.get("month")
    if year and month:
        return f"{year:04d}-{month:02d}"
    if year:
        return f"{year:04d}"
    return None


def _dash_date_range(node: Optional[dict]) -> DateRange:
    """dash uses `dateRange: {start: {...}, end: {...}}` directly."""
    if not node:
        return DateRange()
    return DateRange(
        start=_dash_fmt_date(node.get("start")),
        end=_dash_fmt_date(node.get("end")),
    )


def _dash_image_url(node: Optional[dict]) -> Optional[str]:
    """dash images: {'displayImageReference': {'vectorImage': {rootUrl, artifacts}}}
    or occasionally a direct vectorImage. Reuse the classic VectorImage logic."""
    if not node:
        return None
    ref = node.get("displayImageReference") or {}
    vector = ref.get("vectorImage") or node.get("vectorImage") or node
    return _vector_image_url(vector)


def _dash_type(entity: dict) -> str:
    return entity.get("$type") or entity.get("$recipeType") or ""


def parse_profile_dash(
    public_id: str,
    dash_payload: dict,
    skills_payload: Optional[dict] = None,
    contact_payload: Optional[dict] = None,
) -> Profile:
    included = dash_payload.get("included") or []

    base: dict = {}
    experience: list[Experience] = []
    education: list[Education] = []
    certifications: list[Certification] = []
    languages: list[Language] = []
    skills: list[str] = []

    for e in included:
        t = _dash_type(e)
        if t.endswith("profile.Profile") and not base:
            base = e
        elif t.endswith("profile.Position"):
            experience.append(
                Experience(
                    title=e.get("title"),
                    company=e.get("companyName"),
                    location=e.get("locationName") or e.get("geoLocationName"),
                    description=e.get("description"),
                    employment_type=e.get("employmentType"),
                    date_range=_dash_date_range(e.get("dateRange")),
                )
            )
        elif t.endswith("profile.Education"):
            education.append(
                Education(
                    school=e.get("schoolName"),
                    degree=e.get("degreeName"),
                    field_of_study=e.get("fieldOfStudy"),
                    description=e.get("description"),
                    date_range=_dash_date_range(e.get("dateRange")),
                )
            )
        elif t.endswith("profile.Certification"):
            certifications.append(
                Certification(
                    name=e.get("name"),
                    authority=e.get("authority"),
                    license_number=e.get("licenseNumber"),
                    url=e.get("url"),
                    date_range=_dash_date_range(e.get("dateRange")),
                )
            )
        elif t.endswith("profile.Language") or t.endswith("profile.ProfileLanguage"):
            languages.append(
                Language(name=e.get("name"), proficiency=e.get("proficiency"))
            )
        elif t.endswith("profile.Skill"):
            if e.get("name"):
                skills.append(e["name"])

    first = base.get("firstName")
    last = base.get("lastName")
    full = " ".join(x for x in [first, last] if x) or None

    # Prefer the dedicated skills endpoint if provided.
    if skills_payload:
        endpoint_skills = [
            s.get("name")
            for s in skills_payload.get("elements", []) or []
            if s.get("name")
        ]
        if endpoint_skills:
            skills = endpoint_skills

    return Profile(
        public_id=public_id,
        profile_url=f"https://www.linkedin.com/in/{public_id}/",
        first_name=first,
        last_name=last,
        full_name=full,
        headline=base.get("headline"),
        location=base.get("geoLocationName") or base.get("locationName"),
        country=base.get("geoCountryName"),
        industry=base.get("industryName"),
        about=base.get("summary"),
        images=ProfileImages(
            profile_picture=_dash_image_url(base.get("profilePicture")),
            background_image=_dash_image_url(base.get("backgroundPicture")),
        ),
        experience=experience,
        education=education,
        skills=skills,
        certifications=certifications,
        languages=languages,
    )


def parse_profile_auto(
    public_id: str,
    raw: dict,
    skills_payload: Optional[dict] = None,
    contact_payload: Optional[dict] = None,
) -> Profile:
    """Dispatch to the right parser based on the tagged format from the client."""
    if raw.get("format") == "dash":
        return parse_profile_dash(
            public_id, raw.get("data") or {}, skills_payload, contact_payload
        )
    return parse_profile(
        public_id, raw.get("data") or {}, skills_payload, contact_payload
    )


def parse_profile(
    public_id: str,
    profile_view: dict,
    skills_payload: Optional[dict] = None,
    contact_payload: Optional[dict] = None,
) -> Profile:
    p = profile_view.get("profile") or {}

    first = p.get("firstName")
    last = p.get("lastName")
    full = " ".join(x for x in [first, last] if x) or None

    location = p.get("locationName") or (
        (p.get("location") or {}).get("basicLocation", {}).get("countryCode")
    )

    # Skills: prefer the dedicated /skills endpoint (fuller list), fall back to
    # the skillView embedded in profileView.
    skills: list[str] = []
    if skills_payload:
        skills = [
            e.get("name")
            for e in skills_payload.get("elements", []) or []
            if e.get("name")
        ]
    if not skills:
        skills = _skills_from_view(profile_view)

    return Profile(
        public_id=public_id,
        profile_url=f"https://www.linkedin.com/in/{public_id}/",
        first_name=first,
        last_name=last,
        full_name=full,
        headline=p.get("headline"),
        location=location,
        country=p.get("geoCountryName"),
        industry=p.get("industryName"),
        about=p.get("summary"),
        images=_extract_images(p),
        experience=_experiences(profile_view),
        education=_education(profile_view),
        skills=skills,
        certifications=_certifications(profile_view),
        languages=_languages(profile_view),
    )
