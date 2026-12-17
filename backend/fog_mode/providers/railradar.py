"""RailRadar live status client and response normalizer."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

import httpx
from dateutil import parser as dt_parser

from fog_mode.contracts import NormalizedTrainUpdate, PlatformInfo, TimingBasis, TrainStatus
from fog_mode.timetable import IST, make_run_id


def _parse_dt(val: Any, default: datetime) -> datetime:
    if not val:
        return default
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=IST)
    parsed = dt_parser.parse(str(val))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def _map_status(raw_status: Any) -> TrainStatus:
    s = str(raw_status or "RUNNING").strip().upper().replace("-", "_")
    mapping = {
        "RUNNING": TrainStatus.RUNNING,
        "ON_TIME": TrainStatus.RUNNING,
        "DELAYED": TrainStatus.RUNNING,
        "NOT_STARTED": TrainStatus.SCHEDULED,
        "ARRIVED": TrainStatus.ARRIVED,
        "COMPLETED": TrainStatus.ARRIVED,
        "CANCELLED": TrainStatus.CANCELLED,
        "CANCELED": TrainStatus.CANCELLED,
        "SHORT_TERMINATED": TrainStatus.SHORT_TERMINATED,
        "DIVERTED": TrainStatus.DIVERTED,
        "RESCHEDULED": TrainStatus.RESCHEDULED,
        "SCHEDULED": TrainStatus.SCHEDULED,
    }
    return mapping.get(s, TrainStatus.RUNNING)


def _map_basis(raw_basis: Any, is_live: bool) -> TimingBasis:
    b = str(raw_basis or "").strip().upper()
    if b in TimingBasis.__members__:
        return TimingBasis[b]
    return TimingBasis.PREDICTED if is_live else TimingBasis.ESTIMATED


def normalize_railradar_payload(
    payload: dict[str, Any],
    train_number: str,
    origin_date: date,
    interchange_station: Optional[str] = None,
    fetched_at: Optional[datetime] = None,
) -> Optional[NormalizedTrainUpdate]:
    """Normalize RailRadar API response into the frozen NormalizedTrainUpdate contract."""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return None

    now = fetched_at or datetime.now(tz=timezone.utc)
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}

    resp_train = str(data.get("trainNumber") or data.get("train_number") or train_number).strip()
    if resp_train != train_number.strip():
        return None

    observed_raw = (
        data.get("lastUpdatedAt")
        or data.get("last_updated_at")
        or meta.get("lastUpdatedAt")
        or meta.get("timestamp")
    )
    observed_at = _parse_dt(observed_raw, now)
    is_live = bool(data.get("isLive", data.get("is_live", True)))

    current_loc = data.get("currentLocation") or data.get("current_station") or data.get("last_station")
    if isinstance(current_loc, dict):
        last_station = str(current_loc.get("stationCode") or current_loc.get("code") or "UNK").upper()
    else:
        last_station = str(current_loc or "UNK").upper()

    next_halt = data.get("nextHalt") or data.get("next_station")
    if isinstance(next_halt, dict):
        next_station = str(next_halt.get("stationCode") or next_halt.get("code") or "").upper() or None
    elif next_halt:
        next_station = str(next_halt).upper()
    else:
        next_station = None

    delay_raw = data.get("delayMinutes", data.get("delay_min", data.get("delay", 0)))
    try:
        delay_min = int(round(float(delay_raw)))
    except (TypeError, ValueError):
        return None

    # Look up interchange predicted arrival from top-level or route halts
    eta_dt: Optional[datetime] = None
    eta_raw = data.get("interchangePredictedArrival") or data.get("interchange_eta")
    platform_num: Optional[str] = None
    platform_station = interchange_station or last_station

    route = data.get("route") or data.get("halts") or []
    halt_provenance = None
    if isinstance(route, list) and interchange_station:
        tgt = interchange_station.strip().upper()
        for halt in route:
            if not isinstance(halt, dict):
                continue
            code = str(halt.get("stationCode") or halt.get("station_code") or halt.get("code") or "").upper()
            if code == tgt:
                eta_raw = (
                    eta_raw
                    or halt.get("actualArrival")
                    or halt.get("expectedArrival")
                    or halt.get("predictedArrival")
                    or halt.get("eta")
                )
                platform_num = halt.get("platform") or halt.get("platformNumber")
                halt_provenance = halt.get("provenance")
                platform_station = tgt
                break

    if eta_raw:
        eta_dt = _parse_dt(eta_raw, now)

    if platform_num is None and data.get("platform"):
        plat = data["platform"]
        if isinstance(plat, dict):
            platform_num = plat.get("number")
            platform_station = str(plat.get("station") or platform_station).upper()
        else:
            platform_num = str(plat)

    speed_raw = data.get("speedKmh", data.get("speed_kmh"))
    if speed_raw is None and isinstance(current_loc, dict):
        speed_raw = current_loc.get("speedKmh", current_loc.get("speed_kmh"))
    speed_kmh = float(speed_raw) if speed_raw is not None else None

    flags: list[str] = []
    if observed_raw is None:
        flags.append("missing_observed_timestamp")

    return NormalizedTrainUpdate(
        run_id=make_run_id(train_number, origin_date),
        train_number=train_number.strip(),
        origin_date=origin_date,
        observed_at=observed_at,
        fetched_at=now,
        source="railradar",
        schema_version=1,
        last_station=last_station,
        next_station=next_station,
        delay_min=delay_min,
        status=_map_status(data.get("status") or data.get("trainStatus")),
        timing_basis=_map_basis(halt_provenance or data.get("provenance") or data.get("timingBasis"), is_live),
        is_live=is_live,
        interchange_eta=eta_dt,
        platform=PlatformInfo(station=platform_station, number=str(platform_num) if platform_num else None),
        speed_kmh=speed_kmh,
        flags=flags,
    )


class RailRadarProvider:
    """HTTP client for RailRadar live running status API with bounded retries."""

    name = "railradar"

    def __init__(self, api_key: str, base_url: str, timeout_sec: float = 8.0) -> None:
        self.api_key = api_key.strip().strip('"').strip("'")
        cleaned = base_url.rstrip("/")
        if cleaned.endswith("/api/v1"):
            cleaned = cleaned[:-7] + "/v1"
        self.base_url = cleaned
        self.timeout_sec = timeout_sec

    def fetch_train_status(
        self,
        train_number: str,
        origin_date: date,
        interchange_station: Optional[str] = None,
        authoritative_refresh: bool = False,
    ) -> tuple[Optional[NormalizedTrainUpdate], dict[str, Any]]:
        if not self.api_key:
            raise RuntimeError("RAILRADAR_API_KEY is not configured")

        params: dict[str, Any] = {
            "date": origin_date.isoformat(),
        }
        if authoritative_refresh:
            params["authoritative"] = "true"

        headers = {
            "X-Api-Key": self.api_key,
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        url = f"{self.base_url}/trains/{train_number.strip()}/live"

        last_exc: Optional[Exception] = None
        for _attempt in range(2):
            try:
                with httpx.Client(timeout=self.timeout_sec) as client:
                    resp = client.get(url, params=params, headers=headers)
                    resp.raise_for_status()
                    payload = resp.json()
                    normalized = normalize_railradar_payload(
                        payload=payload,
                        train_number=train_number,
                        origin_date=origin_date,
                        interchange_station=interchange_station,
                    )
                    return normalized, payload
            except Exception as exc:
                last_exc = exc
        raise RuntimeError(f"RailRadar request failed: {last_exc}")

    def fetch_train_timetable(self, train_number: str) -> Optional[dict[str, Any]]:
        """Fetch route/timetable metadata for any train from RailRadar /v1/trains/{number}."""
        if not self.api_key:
            return None
        headers = {
            "X-Api-Key": self.api_key,
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        for path in (f"/trains/{train_number.strip()}", f"/trains/{train_number.strip()}/live"):
            try:
                with httpx.Client(timeout=self.timeout_sec) as client:
                    resp = client.get(f"{self.base_url}{path}", headers=headers)
                    if resp.status_code == 200:
                        return resp.json()
            except Exception:
                continue
        return None
