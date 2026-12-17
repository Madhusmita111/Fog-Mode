"""RailCore secondary fallback live status client and response normalizer."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

import httpx
from dateutil import parser as dt_parser

from fog_mode.contracts import NormalizedTrainUpdate, PlatformInfo, TimingBasis, TrainStatus
from fog_mode.timetable import IST, make_run_id


def normalize_railcore_payload(
    payload: dict[str, Any],
    train_number: str,
    origin_date: date,
    interchange_station: Optional[str] = None,
    fetched_at: Optional[datetime] = None,
) -> Optional[NormalizedTrainUpdate]:
    """Normalize RailCore v1 live API payload into NormalizedTrainUpdate."""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return None

    now = fetched_at or datetime.now(tz=timezone.utc)
    obs_raw = data.get("last_reported_at") or data.get("updated_at") or data.get("timestamp")
    observed_at = dt_parser.parse(str(obs_raw)) if obs_raw else now
    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=IST)

    last_station = str(
        data.get("current_station_code")
        or data.get("current_station")
        or data.get("station_code")
        or "UNK"
    ).upper()
    next_station = str(data.get("next_station_code") or data.get("next_station") or "").upper() or None

    delay_raw = data.get("delay_minutes", data.get("delay", 0))
    try:
        delay_min = int(round(float(delay_raw)))
    except (TypeError, ValueError):
        return None

    cancellation = data.get("cancellation") if isinstance(data.get("cancellation"), dict) else {}
    if cancellation.get("fully_cancelled"):
        status = TrainStatus.CANCELLED
    else:
        status_str = str(data.get("status") or "RUNNING").upper().replace("-", "_")
        status = TrainStatus[status_str] if status_str in TrainStatus.__members__ else TrainStatus.RUNNING

    eta_dt: Optional[datetime] = None
    platform_num: Optional[str] = None
    platform_station = interchange_station or last_station

    # Search stations list for interchange ETA & platform
    stations = data.get("stations") or data.get("route") or []
    if isinstance(stations, list) and interchange_station:
        tgt = interchange_station.strip().upper()
        for st in stations:
            if not isinstance(st, dict):
                continue
            code = str(st.get("station_code") or st.get("stationCode") or st.get("code") or "").upper()
            if code == tgt:
                eta_raw = st.get("eta") or st.get("actual_arrival") or st.get("expected_arrival")
                if eta_raw:
                    eta_dt = dt_parser.parse(str(eta_raw))
                    if eta_dt.tzinfo is None:
                        eta_dt = eta_dt.replace(tzinfo=IST)
                platform_num = st.get("platform") or st.get("platform_number")
                platform_station = tgt
                break

    if eta_dt is None and data.get("eta"):
        eta_dt = dt_parser.parse(str(data["eta"]))
        if eta_dt.tzinfo is None:
            eta_dt = eta_dt.replace(tzinfo=IST)

    speed_raw = data.get("speed_kmph", data.get("speed_kmh"))
    speed_kmh = float(speed_raw) if speed_raw is not None else None

    return NormalizedTrainUpdate(
        run_id=make_run_id(train_number, origin_date),
        train_number=train_number.strip(),
        origin_date=origin_date,
        observed_at=observed_at,
        fetched_at=now,
        source="railcore",
        schema_version=1,
        last_station=last_station,
        next_station=next_station,
        delay_min=delay_min,
        status=status,
        timing_basis=TimingBasis.ESTIMATED,
        is_live=bool(data.get("is_live", status != TrainStatus.SCHEDULED)),
        interchange_eta=eta_dt,
        platform=PlatformInfo(
            station=platform_station,
            number=str(platform_num) if platform_num else None,
        ),
        speed_kmh=speed_kmh,
        flags=[] if obs_raw else ["missing_observed_timestamp"],
    )


class RailCoreProvider:
    """Secondary fallback provider queried when RailRadar is unavailable, stale, or suspicious."""

    name = "railcore"

    def __init__(self, api_key: str, base_url: str, timeout_sec: float = 8.0) -> None:
        self.api_key = api_key.strip().strip('"').strip("'")
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec

    def fetch_train_status(
        self,
        train_number: str,
        origin_date: date,
        interchange_station: Optional[str] = None,
        authoritative_refresh: bool = False,
    ) -> tuple[Optional[NormalizedTrainUpdate], dict[str, Any]]:
        if not self.api_key:
            raise RuntimeError("RAILCORE_API_KEY is not configured")

        headers = {
            "X-RailCore-Key": self.api_key,
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        url = f"{self.base_url}/trains/{train_number.strip()}/live"
        params = {"date": origin_date.isoformat()}

        with httpx.Client(timeout=self.timeout_sec) as client:
            resp = client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
            normalized = normalize_railcore_payload(
                payload=payload,
                train_number=train_number,
                origin_date=origin_date,
                interchange_station=interchange_station,
            )
            return normalized, payload
