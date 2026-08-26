"""Public response schema for the API. This is the structured JSON we return to
callers — deliberately clean and stable, decoupled from LinkedIn's raw Voyager
payloads."""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class DateRange(BaseModel):
    start: Optional[str] = None  # "YYYY-MM" or "YYYY"
    end: Optional[str] = None    # None => present/ongoing


class Experience(BaseModel):
    title: Optional[str] = None
    company: Optional[str] = None
    company_linkedin_url: Optional[str] = None
    employment_type: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    date_range: DateRange = Field(default_factory=DateRange)


class Education(BaseModel):
    school: Optional[str] = None
    degree: Optional[str] = None
    field_of_study: Optional[str] = None
    description: Optional[str] = None
    date_range: DateRange = Field(default_factory=DateRange)


class Certification(BaseModel):
    name: Optional[str] = None
    authority: Optional[str] = None
    license_number: Optional[str] = None
    url: Optional[str] = None
    date_range: DateRange = Field(default_factory=DateRange)


class Language(BaseModel):
    name: Optional[str] = None
    proficiency: Optional[str] = None


class ProfileImages(BaseModel):
    profile_picture: Optional[str] = None
    background_image: Optional[str] = None


class Profile(BaseModel):
    public_id: Optional[str] = None
    profile_url: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    full_name: Optional[str] = None
    headline: Optional[str] = None
    location: Optional[str] = None
    country: Optional[str] = None
    industry: Optional[str] = None
    about: Optional[str] = None
    connections: Optional[str] = None
    images: ProfileImages = Field(default_factory=ProfileImages)
    experience: List[Experience] = Field(default_factory=list)
    education: List[Education] = Field(default_factory=list)
    skills: List[str] = Field(default_factory=list)
    certifications: List[Certification] = Field(default_factory=list)
    languages: List[Language] = Field(default_factory=list)


class ProfileResponse(BaseModel):
    ok: bool = True
    source: str = "linkedin-voyager"
    input_url: str
    profile: Profile


class ErrorResponse(BaseModel):
    ok: bool = False
    error: str
    detail: Optional[str] = None
