"""Public contracts and strict operator input models."""
from datetime import datetime
from typing import Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Wan = Literal["primary", "backup"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Monitor(Input):
    interval: float = Field(ge=.25, le=3600)
    timeout: int = Field(ge=1, le=60)
    latency_ms: float = Field(gt=0)
    loss_percent: float = Field(gt=0, le=100)


class Policy(Input):
    failures: int = Field(ge=1, le=10000)
    eligible: int = Field(ge=1, le=10000)
    recovery: int = Field(ge=1, le=10000)
    hold_down: float = Field(ge=0, le=86400)
    auto_failback: bool
    degraded_unhealthy: bool


class Settings(Input):
    revision: str = Field(min_length=1, max_length=64)
    monitor: Monitor
    policy: Policy


    @classmethod
    def defaults(cls, revision):
        return cls(revision=revision,
                   monitor=Monitor(interval=5, timeout=2, latency_ms=150, loss_percent=20),
                   policy=Policy(failures=3, eligible=3, recovery=6, hold_down=30,
                                 auto_failback=True, degraded_unhealthy=True))


class Configuration(BaseModel):
    defaults: Settings
    requested: Settings
    observed: Settings | None
    applied: bool


class Profile(Input):
    wan: Literal["primary", "backup", "all"]
    revision: int = Field(ge=0)
    delay_ms: int = Field(ge=0, le=2000)
    loss_percent: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def reset_only(self):
        if self.wan == "all" and (self.delay_ms or self.loss_percent):
            raise ValueError("Both WANs can only be reset")
        return self


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    kind: Literal["request-failback", "verify-route", "simulate"]
    profile: Profile | None = None

    @model_validator(mode="after")
    def require_profile(self):
        if (self.kind == "simulate") != (self.profile is not None):
            raise ValueError("Only simulation requires a profile")
        return self


class Action(Command):
    session: str
    expires: float
    requested_at: datetime
    outcome: Literal["requested", "dispatched", "confirmed", "rejected", "failed", "uncertain", "expired"]
    result: dict | None


class Probe(BaseModel):
    status: str
    reason: str | None
    elapsed_ms: float | None
    model_config = ConfigDict(extra="allow")


class Echo(Probe):
    sent: int | None
    received: int | None
    mean_rtt_ms: float | None
    loss_percent: float | None


class DNS(Probe):
    rcode: str | None
    answers: list[str] | None


class HTTP(Probe):
    code: int | None
    body: str | None


class Sample(BaseModel):
    name: Wan
    interface: str
    source: str
    target: str
    started_at: datetime
    completed_at: datetime
    state: Literal["healthy", "degraded", "down", "unknown"]
    reasons: list[str]
    transition: dict | None
    route: Probe
    icmp: Echo
    dns: DNS
    http: HTTP


class Status(BaseModel):
    simulation: dict | None
    saved_revision: str
    pending_action: str | None
    failback_block: str | None
    latest_event_id: int | None
    laboratory: Literal["absent", "partial", "present", "connected"]
    controller: Literal["offline", "stale", "running", "starting"]
    monitoring: Literal["unavailable", "stale", "live"]
    storage: Literal["ok", "error"]
    active_route: Wan | None
    observed_at: datetime | None
    last_route: Wan | None
    wans: dict[Wan, Sample]
    stale: bool
    session: str | None
    round: int | None
    applied_revision: str | None
    policy: Policy | None
    interval_s: float | None
    unhealthy_streak: dict[Wan, int] | None
    backup_qualified: bool | None
    healthy_streak: dict[Wan, int] | None
    hold_remaining_s: float | None


class MeasurementRow(BaseModel):
    id: int
    session: str
    seq: int
    wan: Wan
    at: datetime
    payload: Sample
    mean_rtt_ms_segment: int | None = None
    loss_percent_segment: int | None = None
    health_segment: int | None = None


class EventRow(BaseModel):
    id: int
    session: str | None
    seq: int | None
    at: datetime
    kind: str
    payload: dict


Row = TypeVar("Row")


class Page(BaseModel, Generic[Row]):
    items: list[Row]
    next_cursor: int | None
    start: datetime
    end: datetime


class Summary(BaseModel):
    wan: Wan
    samples: int
    first_at: datetime
    last_at: datetime
    healthy: int
    degraded: int
    down: int
    unknown: int
    min_rtt_ms: float | None
    max_rtt_ms: float | None
    mean_rtt_ms: float | None
    mean_loss_percent: float | None
    missing_rtt: int
    missing_loss: int


class Report(BaseModel):
    start: datetime
    end: datetime
    wans: dict[Wan, Summary]
    event_count: int
    switches: int
    failed_actions: int
    collection_gaps: int
