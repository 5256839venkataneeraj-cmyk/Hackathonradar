"""Shared Pydantic models matching Addendum F, G, H, and Step 3 source adapter config."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

EventType = Literal["hackathon", "workshop", "conference", "competition", "other"]
EligibilityLabel = Literal["eligible", "likely eligible", "not eligible", "unclear"]
EventStatus = Literal["open", "closed", "cancelled", "postponed", "unverified"]
RequestMode = Literal["any", "online", "hybrid", "on-site"]
ListingMethod = Literal["fetch", "agent"]

_STRING_EVENT_FIELDS = (
    "event_name",
    "organiser",
    "start_date",
    "end_date",
    "registration_deadline",
    "mode",
    "venue",
    "region",
    "eligibility_text",
    "eligibility_reason",
    "team_size",
    "fee",
    "prize_pool",
    "event_url",
    "registration_url",
    "retrieved_at",
    "rank_reason",
)


class SourceConfig(BaseModel):
    """Single source entry from config/sources.json."""

    name: str
    url: str
    listing: ListingMethod
    goal: str | None = None

    @model_validator(mode="after")
    def _validate_goal_when_agent(self) -> SourceConfig:
        self.name = self.name.strip().lower()
        self.url = self.url.strip()
        if self.listing == "agent" and (not self.goal or not self.goal.strip()):
            raise ValueError(f"Source '{self.name}' uses listing='agent' and must define 'goal'.")
        return self


class Profile(BaseModel):
    """Student profile used for eligibility and ranking."""

    institution: str = "VIT"
    year_of_study: int = Field(default=1, ge=1, le=6)
    team_size: int = Field(default=1, ge=1, le=20)


class RadarRequest(BaseModel):
    """Unified request object for CLI and API (Addendum F)."""

    time_window_days: int = Field(default=60, ge=1, le=365)
    interests: list[str] = Field(default_factory=list)
    mode: RequestMode = "any"
    region: str | None = None
    profile: Profile = Field(default_factory=Profile)
    sources: list[str] | None = None


class EventSource(BaseModel):
    """One platform listing/detail link where this event was found."""

    platform: str
    url: str


class FailedSource(BaseModel):
    """Failed source details in output/events.json (Addendum G)."""

    name: str
    reason: str
    code: str = "unknown"


class CostSummary(BaseModel):
    """TinyFish usage and estimated spend counters for a run (Addendum I)."""

    search_calls: int = 0
    fetch_urls: int = 0
    agent_calls: int = 0
    agent_steps: int = 0
    estimated_spend_usd: float = 0.0
    cache_hits: int = 0
    peak_concurrency: int = 0


class Event(BaseModel):
    """Exact 25-field event object required by Addendum H."""

    event_name: str = "not stated"
    organiser: str = "not stated"
    type: EventType = "other"
    start_date: str = "not stated"
    end_date: str = "not stated"
    registration_deadline: str = "not stated"
    mode: str = "not stated"
    venue: str = "not stated"
    region: str = "not stated"
    eligibility_text: str = "not stated"
    eligibility_label: EligibilityLabel = "unclear"
    eligibility_reason: str = "Eligibility rules have not been evaluated yet."
    team_size: str = "not stated"
    fee: str = "not stated"
    prize_pool: str = "not stated"
    themes: list[str] = Field(default_factory=lambda: ["not stated"])
    event_url: str = "not stated"
    registration_url: str = "not stated"
    sources: list[EventSource] = Field(default_factory=list)
    retrieved_at: str = "not stated"
    status: EventStatus = "unverified"
    link_verified: bool = False
    days_left: int | Literal["not stated"] = "not stated"
    match_score: int | float = 0
    rank_reason: str = "Ranking not evaluated yet."

    @model_validator(mode="after")
    def _coerce_missing_values(self) -> Event:
        """Ensure missing string fields are always 'not stated' (never None or '')."""
        for field_name in _STRING_EVENT_FIELDS:
            val = getattr(self, field_name)
            if val is None or (isinstance(val, str) and not val.strip()):
                setattr(self, field_name, "not stated")
        cleaned_themes = [t.strip() for t in self.themes if isinstance(t, str) and t.strip()]
        self.themes = cleaned_themes or ["not stated"]
        return self


class EventsOutput(BaseModel):
    """Exact top-level shape of output/events.json (Addendum G)."""

    retrieved_at: str
    request: dict[str, Any]
    total_events: int
    sources_used: list[str] = Field(default_factory=list)
    failed_sources: list[FailedSource] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)
    explanation: str | None = None
