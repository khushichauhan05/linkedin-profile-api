"""Offline unit tests: URL parsing + Voyager payload -> schema mapping.
No network / no credentials required. Run with:  python -m pytest -q
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from app.parser import parse_profile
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
