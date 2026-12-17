"""Train data provider interfaces and composite fallback orchestration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Optional, Protocol

from fog_mode.contracts import NormalizedTrainUpdate


class TrainDataProvider(Protocol):
    """Protocol implemented by live railway APIs and the replay simulator."""

    name: str

    def fetch_train_status(
        self,
        train_number: str,
        origin_date: date,
        interchange_station: Optional[str] = None,
        authoritative_refresh: bool = False,
    ) -> tuple[Optional[NormalizedTrainUpdate], dict[str, Any]]:
        """Fetch and normalize live running status for a train run."""
        ...


@dataclass
class ProviderFetchResult:
    """Result of querying primary and optional fallback/comparison providers."""

    primary: Optional[NormalizedTrainUpdate] = None
    secondary: Optional[NormalizedTrainUpdate] = None
    raw_payloads: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class CompositeTrainProvider:
    """Orchestrates primary provider, selective refresh, and secondary fallback."""

    def __init__(
        self,
        primary: Optional[TrainDataProvider] = None,
        secondary: Optional[TrainDataProvider] = None,
        stale_threshold_min: float = 15.0,
    ) -> None:
        self.primary = primary
        self.secondary = secondary
        self.stale_threshold_min = stale_threshold_min

    def fetch_with_fallback(
        self,
        train_number: str,
        origin_date: date,
        interchange_station: Optional[str] = None,
        now: Optional[datetime] = None,
        force_compare_secondary: bool = False,
    ) -> ProviderFetchResult:
        """Fetch from primary, selectively refresh if stale, and fall back to secondary on failure/anomaly."""
        result = ProviderFetchResult()
        eval_now = now or datetime.utcnow()

        if self.primary is not None:
            try:
                upd, raw = self.primary.fetch_train_status(
                    train_number=train_number,
                    origin_date=origin_date,
                    interchange_station=interchange_station,
                    authoritative_refresh=False,
                )
                if raw:
                    result.raw_payloads.append({"provider": self.primary.name, "payload": raw})
                result.primary = upd
            except Exception as exc:
                result.errors.append(f"{self.primary.name}_error:{type(exc).__name__}")

        needs_fallback = result.primary is None
        needs_refresh = False

        if result.primary is not None:
            obs_naive = result.primary.observed_at.replace(tzinfo=None)
            now_naive = eval_now.replace(tzinfo=None)
            age_min = (now_naive - obs_naive).total_seconds() / 60.0
            if age_min > self.stale_threshold_min or not result.primary.is_live:
                needs_refresh = True
                needs_fallback = True
            if "suspicious_jump" in result.primary.flags:
                needs_fallback = True

        # Selective authoritative refresh (never on every poll to protect quota)
        if needs_refresh and self.primary is not None:
            try:
                refreshed, raw = self.primary.fetch_train_status(
                    train_number=train_number,
                    origin_date=origin_date,
                    interchange_station=interchange_station,
                    authoritative_refresh=True,
                )
                if raw:
                    result.raw_payloads.append({"provider": f"{self.primary.name}_refresh", "payload": raw})
                if refreshed is not None and refreshed.observed_at >= result.primary.observed_at:
                    result.primary = refreshed
            except Exception as exc:
                result.errors.append(f"{self.primary.name}_refresh_error:{type(exc).__name__}")

        if (needs_fallback or force_compare_secondary) and self.secondary is not None:
            try:
                sec_upd, sec_raw = self.secondary.fetch_train_status(
                    train_number=train_number,
                    origin_date=origin_date,
                    interchange_station=interchange_station,
                    authoritative_refresh=False,
                )
                if sec_raw:
                    result.raw_payloads.append({"provider": self.secondary.name, "payload": sec_raw})
                result.secondary = sec_upd
                if result.primary is None and sec_upd is not None:
                    result.primary = sec_upd
                    result.secondary = None
            except Exception as exc:
                result.errors.append(f"{self.secondary.name}_error:{type(exc).__name__}")

        return result
