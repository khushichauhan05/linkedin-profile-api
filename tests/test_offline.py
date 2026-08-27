"""Offline unit tests: URL parsing + Voyager payload -> schema mapping.
No network / no credentials required. Run with:  python -m pytest -q
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from app.parser import parse_profile, parse_profile_auto, parse_profile_dash
from app.urls import InvalidProfileURL, extract_public_id


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.linkedin.com/in/khushi-chauhan/", "khushi-chauhan"),
        ("https://linkedin.com/in/khushi-chauhan", "khushi-chauhan"),
        ("http://in.linkedin.com/in/khushi-chauhan/en", "khushi-chauhan"),
        ("linkedin.com/in/khushi-chauhan", "khushi-chauhan"),
        ("khushi-chauhan", "khushi-chauhan"),
        ("https://www.linkedin.com/in/some%2Duser/", "some-user"),
    ],
)
def test_extract_public_id(url, expected):
    assert extract_public_id(url) == expected


@pytest.mark.parametrize("bad", ["", "https://example.com/in/foo", "https://x.com"])
def test_extract_public_id_invalid(bad):
    with pytest.raises(InvalidProfileURL):
        extract_public_id(bad)


SAMPLE_PROFILE_VIEW = {
    "profile": {
        "firstName": "Khushi",
        "lastName": "Chauhan",
        "headline": "AI Engineer",
        "summary": "I build ML systems.",
        "locationName": "Bengaluru, Karnataka, India",
        "geoCountryName": "India",
        "industryName": "Software Development",
        "picture": {
            "com.linkedin.common.VectorImage": {
                "rootUrl": "https://media.licdn.com/dms/image/",
                "artifacts": [
                    {"width": 100, "fileIdentifyingUrlPathSegment": "100/pic.jpg"},
                    {"width": 400, "fileIdentifyingUrlPathSegment": "400/pic.jpg"},
                ],
            }
        },
    },
    "positionView": {
        "elements": [
            {
                "title": "AI Engineer",
                "companyName": "Acme",
                "locationName": "Remote",
                "description": "Built RAG systems.",
                "timePeriod": {
                    "startDate": {"month": 6, "year": 2023},
                    "endDate": None,
                },
            }
        ]
    },
    "educationView": {
        "elements": [
            {
                "schoolName": "IIT",
                "degreeName": "B.Tech",
                "fieldOfStudy": "CS",
                "timePeriod": {
                    "startDate": {"year": 2019},
                    "endDate": {"year": 2023},
                },
            }
        ]
    },
    "certificationView": {
        "elements": [
            {"name": "AWS ML", "authority": "Amazon", "url": "https://aws.example"}
        ]
    },
    "languageView": {
        "elements": [{"name": "English", "proficiency": "NATIVE_OR_BILINGUAL"}]
    },
    "skillView": {"elements": [{"name": "Python"}, {"name": "PyTorch"}]},
}


def test_parse_profile_full():
    prof = parse_profile("khushi-chauhan", SAMPLE_PROFILE_VIEW)
    assert prof.full_name == "Khushi Chauhan"
    assert prof.headline == "AI Engineer"
    assert prof.country == "India"
    assert prof.about == "I build ML systems."
    # largest image artifact chosen
    assert prof.images.profile_picture.endswith("400/pic.jpg")
    assert prof.experience[0].company == "Acme"
    assert prof.experience[0].date_range.start == "2023-06"
    assert prof.experience[0].date_range.end is None
    assert prof.education[0].school == "IIT"
    assert prof.education[0].date_range.end == "2023"
    assert "Python" in prof.skills and "PyTorch" in prof.skills
    assert prof.certifications[0].name == "AWS ML"
    assert prof.languages[0].name == "English"


def test_parse_profile_empty():
    prof = parse_profile("nobody", {"profile": {}})
    assert prof.public_id == "nobody"
    assert prof.full_name is None
    assert prof.experience == []
    assert prof.skills == []


def test_skills_endpoint_preferred():
    prof = parse_profile(
        "khushi-chauhan",
        SAMPLE_PROFILE_VIEW,
        skills_payload={"elements": [{"name": "Go"}, {"name": "Rust"}]},
    )
    assert prof.skills == ["Go", "Rust"]


# --------------------------------------------------------------- auth routing
# These verify which auth path authenticate() selects, without any network.
from app.config import Settings
from app.linkedin_client import AuthError, LinkedInClient


def _client(**overrides) -> LinkedInClient:
    base = dict(
        linkedin_li_at="",
        linkedin_jsessionid="ajax:123",  # avoids the network bootstrap
        linkedin_email="",
        linkedin_password="",
    )
    base.update(overrides)
    return LinkedInClient(Settings(**base))


def test_no_credentials_raises_autherror():
    with pytest.raises(AuthError):
        _client().authenticate()


def test_cookie_path_installs_session(monkeypatch):
    called = {"login": False}
    c = _client(linkedin_li_at="AQ_fake_cookie")
    monkeypatch.setattr(c, "_login", lambda: called.__setitem__("login", True))
    c.authenticate()
    assert c._authenticated is True
    assert c.session.cookies.get("li_at") == "AQ_fake_cookie"
    assert called["login"] is False  # cookie present -> no login attempted


def test_login_path_used_when_only_credentials(monkeypatch):
    called = {"login": False}
    c = _client(linkedin_email="a@b.com", linkedin_password="pw")
    monkeypatch.setattr(c, "_login", lambda: called.__setitem__("login", True))
    c.authenticate()
    assert called["login"] is True  # no cookie -> login path chosen


def test_has_credentials_flag():
    assert _client(linkedin_email="a@b.com", linkedin_password="pw")._has_credentials()
    assert not _client(linkedin_email="a@b.com")._has_credentials()
    assert not _client()._has_credentials()


class _FakeResp:
    """Minimal stand-in for a requests.Response."""

    def __init__(self, status_code):
        self.status_code = status_code

    @property
    def is_redirect(self):
        return self.status_code in (301, 302, 303, 307, 308)

    def json(self):
        return {}


def test_redirect_to_login_raises_autherror_not_crash(monkeypatch):
    # A rejected session makes LinkedIn 302 to the login wall. We must surface a
    # clean AuthError, never follow it into a TooManyRedirects crash.
    c = _client(linkedin_li_at="AQ_fake")
    c._authenticated = True  # skip real network auth
    monkeypatch.setattr(c.session, "get", lambda *a, **k: _FakeResp(302))
    with pytest.raises(AuthError):
        c._get("/me")


DASH_PAYLOAD = {
    "included": [
        {
            "$type": "com.linkedin.voyager.dash.identity.profile.Profile",
            "firstName": "Khushi",
            "lastName": "Chauhan",
            "headline": "AI Engineer",
            "summary": "I build ML systems.",
            "geoLocationName": "Bengaluru, Karnataka, India",
            "geoCountryName": "India",
            "industryName": "Software Development",
            "profilePicture": {
                "displayImageReference": {
                    "vectorImage": {
                        "rootUrl": "https://media.licdn.com/dms/image/",
                        "artifacts": [
                            {"width": 100, "fileIdentifyingUrlPathSegment": "100/p.jpg"},
                            {"width": 800, "fileIdentifyingUrlPathSegment": "800/p.jpg"},
                        ],
                    }
                }
            },
        },
        {
            "$type": "com.linkedin.voyager.dash.identity.profile.Position",
            "title": "AI Engineer",
            "companyName": "Acme",
            "locationName": "Remote",
            "description": "Built RAG systems.",
            "dateRange": {"start": {"year": 2023, "month": 6}, "end": None},
        },
        {
            "$type": "com.linkedin.voyager.dash.identity.profile.Education",
            "schoolName": "IIT",
            "degreeName": "B.Tech",
            "fieldOfStudy": "CS",
            "dateRange": {"start": {"year": 2019}, "end": {"year": 2023}},
        },
        {
            "$type": "com.linkedin.voyager.dash.identity.profile.Certification",
            "name": "AWS ML",
            "authority": "Amazon",
        },
        {
            "$type": "com.linkedin.voyager.dash.identity.profile.Language",
            "name": "English",
            "proficiency": "NATIVE_OR_BILINGUAL",
        },
        {
            "$type": "com.linkedin.voyager.dash.identity.profile.Skill",
            "name": "Python",
        },
    ]
}


def test_parse_profile_dash_full():
    prof = parse_profile_dash("khushi-chauhan", DASH_PAYLOAD)
    assert prof.full_name == "Khushi Chauhan"
    assert prof.headline == "AI Engineer"
    assert prof.location == "Bengaluru, Karnataka, India"
    assert prof.country == "India"
    assert prof.about == "I build ML systems."
    assert prof.images.profile_picture.endswith("800/p.jpg")  # largest artifact
    assert prof.experience[0].company == "Acme"
    assert prof.experience[0].date_range.start == "2023-06"
    assert prof.experience[0].date_range.end is None
    assert prof.education[0].school == "IIT"
    assert prof.education[0].date_range.end == "2023"
    assert prof.certifications[0].name == "AWS ML"
    assert prof.languages[0].name == "English"
    assert prof.skills == ["Python"]


def test_parse_profile_auto_dispatch():
    dash = parse_profile_auto("x", {"format": "dash", "data": DASH_PAYLOAD})
    assert dash.full_name == "Khushi Chauhan"
    classic = parse_profile_auto("x", {"format": "classic", "data": SAMPLE_PROFILE_VIEW})
    assert classic.full_name == "Khushi Chauhan"


def test_parse_profile_dash_empty():
    prof = parse_profile_dash("nobody", {"included": []})
    assert prof.public_id == "nobody"
    assert prof.full_name is None
    assert prof.experience == []


def test_redirect_does_not_follow(monkeypatch):
    # Assert we pass allow_redirects=False so requests can't loop.
    captured = {}

    def fake_get(*args, **kwargs):
        captured.update(kwargs)
        return _FakeResp(302)

    c = _client(linkedin_li_at="AQ_fake")
    c._authenticated = True
    monkeypatch.setattr(c.session, "get", fake_get)
    with pytest.raises(AuthError):
        c._get("/me")
    assert captured.get("allow_redirects") is False
