"""Frozen domain contracts for Fog Mode (Project Blueprint Architecture)."""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


class ConnectionStatus(str, Enum):
    """Report 1 Section 5 Status Lifecycle."""

    SAFE = "SAFE"
    WATCH = "WATCH"
    AT_RISK = "AT_RISK"
    LIKELY_MISSED = "LIKELY_MISSED"
    MISSED = "MISSED"
    UNCERTAIN = "UNCERTAIN"


class DataQuality(str, Enum):
    """Five-layer reliability gate verdict."""

    GOOD = "GOOD"
    STALE = "STALE"
    DEGRADED = "DEGRADED"
    CONFLICT = "CONFLICT"
    UNAVAILABLE = "UNAVAILABLE"


class TimingBasis(str, Enum):
    """Provenance of a timing figure."""

    OBSERVED = "OBSERVED"
    PREDICTED = "PREDICTED"
    ESTIMATED = "ESTIMATED"
    SCHEDULED = "SCHEDULED"


class TrainStatus(str, Enum):
    """Operational status of a train run."""

    SCHEDULED = "SCHEDULED"
    RUNNING = "RUNNING"
    ARRIVED = "ARRIVED"
    CANCELLED = "CANCELLED"
    SHORT_TERMINATED = "SHORT_TERMINATED"
    DIVERTED = "DIVERTED"
    RESCHEDULED = "RESCHEDULED"


class AlertType(str, Enum):
    """Alert types matching the status lifecycle."""

    WATCH = "WATCH"
    AT_RISK = "AT_RISK"
    LIKELY_MISSED = "LIKELY_MISSED"
    MISSED = "MISSED"
    UNCERTAIN = "UNCERTAIN"
    CANCELLATION = "CANCELLATION"
    RECOVERED = "RECOVERED"


class PlatformInfo(BaseModel):
    """Platform details for a train at a station."""

    station: str
    number: Optional[str] = None


class NormalizedTrainUpdate(BaseModel):
    """Normalized internal train observation with provenance and quality metadata."""

    run_id: str  # "<train_number>#<origin_date>"
    train_number: str
    origin_date: date
    observed_at: datetime
    fetched_at: datetime
    source: str  # railradar | railcore | replay
    schema_version: int = 1
    last_station: str
    next_station: Optional[str] = None
    delay_min: int
    status: TrainStatus = TrainStatus.RUNNING
    timing_basis: TimingBasis = TimingBasis.PREDICTED
    is_live: bool = True
    interchange_eta: Optional[datetime] = None
    platform: Optional[PlatformInfo] = None
    speed_kmh: Optional[float] = None
    flags: list[str] = Field(default_factory=list)


class AlternativeService(BaseModel):
    """Next suitable verified service if connection is at risk or missed."""

    train_number: str
    train_name: str
    from_station: str
    to_station: str
    scheduled_departure: datetime
    scheduled_arrival: datetime
    caveats: list[str] = Field(
        default_factory=lambda: [
            "Seat availability is not guaranteed.",
            "Verified timetable option; check live running before boarding.",
        ]
    )
    source: str = "verified_timetable"


class RiskResult(BaseModel):
    """Deterministic connection-risk evaluation output."""

    journey_id: str
    evaluated_at: datetime
    status: ConnectionStatus
    data_quality: DataQuality
    slack_minutes: Optional[float] = None
    incoming_eta: Optional[datetime] = None
    connecting_departure: datetime
    transfer_buffer_min: int
    safety_margin_min: int
    data_age_min: Optional[float] = None
    provenance: str = "unavailable"
    source: str = "none"
    passed_interchange: bool = False
    eta_drift_min: Optional[int] = None
    reasons: list[str] = Field(default_factory=list)
    explanation: str = ""
    alternatives: list[AlternativeService] = Field(default_factory=list)


class AlertIntent(BaseModel):
    """Deduplicated alert notification stored in DynamoDB and sent via Amazon SNS."""

    journey_id: str
    seq: int
    type: AlertType
    dedupe_key: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    delivery_status: str = "PENDING"  # PENDING | SENT | FAILED
    delivery_attempts: int = 0


class JourneyCreateRequest(BaseModel):
    """Passenger input from Report 1 Section 1."""

    user_id: str = "demo-user"
    train1_number: str
    train1_boarding_station: str
    train1_boarding_date: date
    interchange_station: str
    train2_number: str
    train2_boarding_date: date
    destination_station: str
    transfer_buffer_min: int = Field(default=10, ge=0, le=240)
    safety_margin_min: int = Field(default=5, ge=0, le=120)
    contact_email: Optional[str] = None
    notify_on_watch: bool = True
    train1_scheduled_arrival_time: Optional[str] = None  # optional HH:MM if timetable unavailable
    train2_scheduled_departure_time: Optional[str] = None  # optional HH:MM if timetable unavailable

    @field_validator(
        "train1_boarding_station",
        "interchange_station",
        "destination_station",
    )
    @classmethod
    def uppercase_station(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("train1_number", "train2_number")
    @classmethod
    def normalize_train_number(cls, v: str) -> str:
        return v.strip()


class JourneyRecord(BaseModel):
    """Persisted passenger journey + latest risk and alert state in DynamoDB."""

    journey_id: str
    user_id: str
    created_at: datetime
    updated_at: datetime
    train1_number: str
    train1_name: str
    train1_run_id: str
    train1_boarding_station: str
    interchange_station: str
    train1_scheduled_arrival: datetime
    train2_number: str
    train2_name: str
    train2_run_id: str
    destination_station: str
    train2_scheduled_departure: datetime
    transfer_buffer_min: int = 10
    safety_margin_min: int = 5
    contact_email: Optional[str] = None
    notify_on_watch: bool = True
    status: ConnectionStatus = ConnectionStatus.UNCERTAIN
    data_quality: DataQuality = DataQuality.UNAVAILABLE
    slack_minutes: Optional[float] = None
    incoming_eta: Optional[datetime] = None
    data_age_min: Optional[float] = None
    provenance: str = "unavailable"
    source: str = "none"
    reasons: list[str] = Field(default_factory=list)
    explanation: str = "Awaiting first train status check."
    alternatives: list[AlternativeService] = Field(default_factory=list)
    last_alert_seq: int = 0
    last_notified_status: Optional[ConnectionStatus] = None
    last_notified_slack: Optional[float] = None
    last_notified_at: Optional[datetime] = None
    next_eval_at: datetime
    active: bool = True
