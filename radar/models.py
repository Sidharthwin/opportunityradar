from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    degree: Optional[str] = None
    branch: Optional[str] = None
    year: Optional[int] = Field(default=None, ge=1, le=10)
    citizenship: Optional[str] = None
    age: Optional[int] = Field(default=None, ge=13, le=100)
    location: Optional[str] = None
    skills: list[str] = Field(default_factory=list, max_length=100)
    interests: list[str] = Field(default_factory=list, max_length=100)
    goals: list[str] = Field(default_factory=list, max_length=30)
    hours_per_week: float = Field(default=10, ge=0, le=100)
    min_lead_hours: int = Field(default=24, ge=0, le=720)
    autonomy: Literal["assist", "balanced", "proactive"] = "balanced"
    min_score: float = Field(default=40, ge=0, le=100)
    approved_facts: list[str] = Field(default_factory=list, max_length=30)
    llm_consent: bool = False


class Eligibility(BaseModel):
    model_config = ConfigDict(extra="forbid")
    degree: list[str] = Field(default_factory=list)
    branch: list[str] = Field(default_factory=list)
    citizenship: list[str] = Field(default_factory=list)
    location: list[str] = Field(default_factory=list)
    year_min: Optional[int] = Field(default=None, ge=1, le=10)
    year_max: Optional[int] = Field(default=None, ge=1, le=10)
    age_min: Optional[int] = Field(default=None, ge=0, le=100)
    age_max: Optional[int] = Field(default=None, ge=0, le=100)


class Opportunity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=500)
    type: str = Field(default="opportunity", max_length=100)
    organiser: str = Field(default="Unknown", max_length=300)
    url: str = Field(max_length=2000)
    deadline: Optional[str] = None
    deadline_kind: Literal["fixed", "rolling", "unknown"] = "unknown"
    deadline_date: Optional[str] = None
    deadline_text: str = Field(default="", max_length=500)
    location: str = Field(default="", max_length=1000)
    source_status: Literal["open", "closed", "unknown"] = "unknown"
    published_at: Optional[str] = None
    event_end: Optional[str] = None
    eligibility_verified: bool = False
    eligibility: Eligibility = Field(default_factory=Eligibility)
    skills: list[str] = Field(default_factory=list)
    interests: list[str] = Field(default_factory=list)
    goals: list[str] = Field(default_factory=list)
    benefits: list[str] = Field(default_factory=list)
    effort_hours: Optional[float] = Field(default=None, ge=0, le=10000)
    requirements: list[str] = Field(default_factory=list)
    description: str = Field(default="", max_length=20000)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value):
        from urllib.parse import urlsplit
        p = urlsplit(value)
        if p.scheme not in ("https", "http") or not p.hostname or p.username or p.password:
            raise ValueError("Use an absolute HTTP(S) source URL without credentials")
        return value

    @field_validator("deadline")
    @classmethod
    def valid_deadline(cls, value):
        if value is not None:
            from .engine import parse_time
            parse_time(value)
        return value

    @field_validator("deadline_date")
    @classmethod
    def valid_date(cls, value):
        if value:
            from datetime import date
            date.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def deadline_consistency(self):
        if self.deadline:
            self.deadline_kind = "fixed"
        elif self.deadline_kind == "fixed":
            raise ValueError("A fixed deadline needs a timestamp with timezone")
        if self.deadline_kind == "rolling" and self.deadline_date:
            raise ValueError("Rolling applications cannot also have a closing date")
        return self


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = "default"
    action: Literal["snapshot", "profile.update", "application.prepare", "application.checklist", "approval.decide", "application.status", "notification.read", "sources.list", "sources.update", "opportunity.import", "opportunity.verify"]
    data: dict[str, Any] = Field(default_factory=dict)


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    kind: Literal["demo", "remotive", "json", "rss", "greenhouse", "devpost", "hackerearth"]
    enabled: bool = True
    url: Optional[str] = Field(default=None, max_length=2000)
    name: Optional[str] = Field(default=None, max_length=120)
    credibility: float = Field(default=0.8, ge=0, le=1)
    min_interval_hours: float = Field(default=6, ge=6, le=720)
    opportunity_type: Optional[Literal["internship", "hackathon", "scholarship", "fellowship", "competition", "research", "opportunity"]] = None

    @field_validator("url")
    @classmethod
    def https_source(cls, value):
        if value is not None:
            from urllib.parse import urlsplit
            p = urlsplit(value)
            if p.scheme != "https" or not p.hostname or p.username or p.password:
                raise ValueError("Source URLs must use HTTPS without embedded credentials")
        return value
