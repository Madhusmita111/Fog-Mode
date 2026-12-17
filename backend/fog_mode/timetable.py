"""Timetable resolution, origin-date rollover, and station profiles."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True)
class StopSchedule:
    station_code: str
    station_name: str
    day_offset: int
    arr_time: Optional[time]
    dep_time: Optional[time]
    distance_km: int
    typical_platform: Optional[str] = None


@dataclass(frozen=True)
class TrainTimetable:
    train_number: str
    train_name: str
    operating_days: tuple[int, ...]  # 0=Mon .. 6=Sun
    timetable_version: str
    stops: tuple[StopSchedule, ...]

    def get_stop(self, station_code: str) -> Optional[StopSchedule]:
        code = station_code.strip().upper()
        for stop in self.stops:
            if stop.station_code == code:
                return stop
        return None

    def stop_index(self, station_code: str) -> int:
        code = station_code.strip().upper()
        for idx, stop in enumerate(self.stops):
            if stop.station_code == code:
                return idx
        return -1


@dataclass(frozen=True)
class StationProfile:
    station_code: str
    station_name: str
    city: str
    platform_to_exit_range_min: tuple[float, float, float]
    exit_queue_range_min: tuple[float, float, float]
    entry_security_range_min: tuple[float, float, float]
    same_station_walk_range_min: tuple[float, float, float]
    entry_to_platform_range_min: tuple[float, float, float]


@dataclass(frozen=True)
class CrossStationPair:
    from_station: str
    to_station: str
    mode: str
    travel_range_min: tuple[float, float, float]


# Verified demo timetables covering both PDF examples + alternatives
DEMO_TIMETABLES: dict[str, TrainTimetable] = {
    # Report 1 Example: 12919 Malwa Express -> BINA -> 12138 / 12156 connecting trains
    "12919": TrainTimetable(
        train_number="12919",
        train_name="Malwa SF Express",
        operating_days=(0, 1, 2, 3, 4, 5, 6),
        timetable_version="2026-12-01",
        stops=(
            StopSchedule("INDB", "Indore Jn", 0, None, time(12, 15), 0, "1"),
            StopSchedule("UJN", "Ujjain Jn", 0, time(13, 40), time(13, 50), 79, "2"),
            StopSchedule("BPL", "Bhopal Jn", 0, time(17, 25), time(17, 35), 263, "3"),
            StopSchedule("VGLJ", "Vidisha", 0, time(18, 25), time(18, 27), 317, "1"),
            StopSchedule("BINA", "Bina Jn", 0, time(19, 30), time(19, 35), 401, "4"),
            StopSchedule("JHS", "VGL Jhansi Jn", 0, time(21, 50), time(21, 58), 554, "2"),
            StopSchedule("GWL", "Gwalior Jn", 0, time(23, 25), time(23, 30), 651, "1"),
            StopSchedule("AGC", "Agra Cantt", 1, time(1, 20), time(1, 25), 769, "2"),
            StopSchedule("NDLS", "New Delhi", 1, time(4, 15), time(4, 30), 964, "6"),
        ),
    ),
    "12138": TrainTimetable(
        train_number="12138",
        train_name="Punjab Mail",
        operating_days=(0, 1, 2, 3, 4, 5, 6),
        timetable_version="2026-12-01",
        stops=(
            StopSchedule("NDLS", "New Delhi", 0, time(5, 10), time(5, 15), 0, "3"),
            StopSchedule("BINA", "Bina Jn", 0, time(20, 25), time(20, 30), 563, "1"),
            StopSchedule("BPL", "Bhopal Jn", 0, time(22, 15), time(22, 25), 701, "2"),
            StopSchedule("NGP", "Nagpur", 1, time(4, 40), time(4, 45), 1091, "1"),
            StopSchedule("CSMT", "Mumbai CSMT", 1, time(19, 35), None, 1928, "12"),
        ),
    ),
    "12156": TrainTimetable(
        train_number="12156",
        train_name="Shaan-e-Bhopal Express",
        operating_days=(0, 1, 2, 3, 4, 5, 6),
        timetable_version="2026-12-01",
        stops=(
            StopSchedule("NDLS", "New Delhi", 0, None, time(14, 0), 0, "5"),
            StopSchedule("BINA", "Bina Jn", 0, time(21, 15), time(21, 20), 563, "2"),
            StopSchedule("BPL", "Bhopal Jn", 0, time(23, 5), None, 701, "1"),
        ),
    ),
    "11078": TrainTimetable(
        train_number="11078",
        train_name="Jhelum Express",
        operating_days=(0, 1, 2, 3, 4, 5, 6),
        timetable_version="2026-12-01",
        stops=(
            StopSchedule("NDLS", "New Delhi", 0, time(11, 15), time(11, 35), 0, "4"),
            StopSchedule("BINA", "Bina Jn", 0, time(22, 5), time(22, 10), 563, "3"),
            StopSchedule("BPL", "Bhopal Jn", 1, time(0, 10), time(0, 20), 701, "4"),
            StopSchedule("NGP", "Nagpur", 1, time(7, 30), time(7, 35), 1091, "3"),
        ),
    ),
    # Report 2 Example: Phagwara (PGW) -> New Delhi (NDLS) -> Anand Vihar (ANVT) -> Guwahati (GHY)
    "12030": TrainTimetable(
        train_number="12030",
        train_name="Amritsar Swarna Shatabdi",
        operating_days=(0, 1, 2, 3, 4, 5, 6),
        timetable_version="2026-12-01",
        stops=(
            StopSchedule("ASR", "Amritsar Jn", 0, None, time(16, 50), 0, "1"),
            StopSchedule("PGW", "Phagwara Jn", 0, time(18, 5), time(18, 7), 99, "1"),
            StopSchedule("LDH", "Ludhiana Jn", 0, time(18, 40), time(18, 45), 135, "2"),
            StopSchedule("UMB", "Ambala Cantt", 0, time(20, 15), time(20, 20), 248, "1"),
            StopSchedule("NDLS", "New Delhi", 0, time(22, 50), None, 448, "2"),
        ),
    ),
    "12506": TrainTimetable(
        train_number="12506",
        train_name="North East Express",
        operating_days=(0, 1, 2, 3, 4, 5, 6),
        timetable_version="2026-12-01",
        stops=(
            StopSchedule("ANVT", "Anand Vihar Terminal", 0, None, time(23, 45), 0, "3"),
            StopSchedule("CNB", "Kanpur Central", 1, time(5, 15), time(5, 20), 427, "5"),
            StopSchedule("PRYJ", "Prayagraj Jn", 1, time(7, 45), time(7, 50), 622, "2"),
            StopSchedule("PNBE", "Patna Jn", 1, time(13, 30), time(13, 40), 986, "4"),
            StopSchedule("GHY", "Guwahati", 2, time(11, 20), None, 1906, "1"),
        ),
    ),
    "12424": TrainTimetable(
        train_number="12424",
        train_name="Dibrugarh Rajdhani",
        operating_days=(0, 1, 2, 3, 4, 5, 6),
        timetable_version="2026-12-01",
        stops=(
            StopSchedule("NDLS", "New Delhi", 0, None, time(16, 20), 0, "16"),
            StopSchedule("CNB", "Kanpur Central", 0, time(21, 5), time(21, 10), 440, "1"),
            StopSchedule("GHY", "Guwahati", 1, time(18, 15), None, 1919, "1"),
        ),
    ),
    "15910": TrainTimetable(
        train_number="15910",
        train_name="Avadh Assam Express",
        operating_days=(0, 1, 2, 3, 4, 5, 6),
        timetable_version="2026-12-01",
        stops=(
            StopSchedule("DLI", "Old Delhi", 0, None, time(7, 22), 0, "4"),
            StopSchedule("ANVT", "Anand Vihar Terminal", 1, time(1, 5), time(1, 15), 18, "2"),
            StopSchedule("GHY", "Guwahati", 2, time(2, 40), None, 1935, "3"),
        ),
    ),
    "12302": TrainTimetable(
        train_number="12302",
        train_name="Howrah Rajdhani",
        operating_days=(0, 1, 2, 3, 4, 5, 6),
        timetable_version="2026-12-01",
        stops=(
            StopSchedule("NDLS", "New Delhi", 0, None, time(16, 55), 0, "8"),
            StopSchedule("HWH", "Howrah Jn", 1, time(9, 55), None, 1447, "9"),
        ),
    ),
}

STATION_PROFILES: dict[str, StationProfile] = {
    "BINA": StationProfile(
        station_code="BINA",
        station_name="Bina Junction",
        city="Bina",
        platform_to_exit_range_min=(2.0, 4.0, 8.0),
        exit_queue_range_min=(0.5, 1.5, 4.0),
        entry_security_range_min=(0.5, 1.0, 3.0),
        same_station_walk_range_min=(4.0, 8.0, 14.0),
        entry_to_platform_range_min=(2.0, 4.0, 8.0),
    ),
    "NDLS": StationProfile(
        station_code="NDLS",
        station_name="New Delhi",
        city="Delhi",
        platform_to_exit_range_min=(4.0, 7.0, 12.0),
        exit_queue_range_min=(2.0, 4.0, 9.0),
        entry_security_range_min=(2.0, 4.0, 8.0),
        same_station_walk_range_min=(6.0, 11.0, 18.0),
        entry_to_platform_range_min=(4.0, 7.0, 13.0),
    ),
    "ANVT": StationProfile(
        station_code="ANVT",
        station_name="Anand Vihar Terminal",
        city="Delhi",
        platform_to_exit_range_min=(3.0, 5.0, 9.0),
        exit_queue_range_min=(1.5, 3.0, 7.0),
        entry_security_range_min=(2.0, 4.0, 9.0),
        same_station_walk_range_min=(5.0, 9.0, 15.0),
        entry_to_platform_range_min=(3.0, 6.0, 11.0),
    ),
    "BPL": StationProfile(
        station_code="BPL",
        station_name="Bhopal Junction",
        city="Bhopal",
        platform_to_exit_range_min=(3.0, 5.0, 9.0),
        exit_queue_range_min=(1.0, 2.0, 5.0),
        entry_security_range_min=(1.0, 2.0, 5.0),
        same_station_walk_range_min=(5.0, 8.0, 14.0),
        entry_to_platform_range_min=(3.0, 5.0, 9.0),
    ),
}

CROSS_STATION_PAIRS: dict[tuple[str, str, str], CrossStationPair] = {
    ("NDLS", "ANVT", "METRO"): CrossStationPair("NDLS", "ANVT", "METRO", (25.0, 34.0, 48.0)),
    ("NDLS", "ANVT", "CAB"): CrossStationPair("NDLS", "ANVT", "CAB", (28.0, 45.0, 75.0)),
    ("NDLS", "ANVT", "AUTO"): CrossStationPair("NDLS", "ANVT", "AUTO", (30.0, 48.0, 80.0)),
    ("NDLS", "ANVT", "BUS"): CrossStationPair("NDLS", "ANVT", "BUS", (35.0, 55.0, 90.0)),
    ("NDLS", "DLI", "METRO"): CrossStationPair("NDLS", "DLI", "METRO", (10.0, 16.0, 25.0)),
    ("NDLS", "DLI", "CAB"): CrossStationPair("NDLS", "DLI", "CAB", (12.0, 22.0, 40.0)),
}


def resolve_origin_date(travel_date_at_station: date, day_offset: int) -> date:
    """Resolve train origin date from boarding/alighting date and stop day offset."""
    return travel_date_at_station - timedelta(days=day_offset)


def make_run_id(train_number: str, origin_date: date) -> str:
    """Construct canonical TrainRun identifier."""
    return f"{train_number.strip()}#{origin_date.isoformat()}"


def scheduled_datetime(origin_date: date, day_offset: int, t: time) -> datetime:
    """Combine origin date, stop day offset, and IST clock time."""
    d = origin_date + timedelta(days=day_offset)
    return datetime.combine(d, t, tzinfo=IST)


def get_timetable(train_number: str) -> Optional[TrainTimetable]:
    """Lookup train timetable from local verified registry."""
    return DEMO_TIMETABLES.get(train_number.strip())


def _parse_hhmm(raw: object) -> Optional[time]:
    if not raw:
        return None
    parts = str(raw).strip().split(":")
    if len(parts) < 2:
        return None
    try:
        return time(int(parts[0]), int(parts[1]))
    except ValueError:
        return None


_DAY_MAP = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def register_railradar_timetable(train_number: str, payload: dict) -> Optional[TrainTimetable]:
    """Parse a RailRadar /v1/trains/{number} response and cache it in DEMO_TIMETABLES."""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return None
    raw_stops = data.get("route") or data.get("stops") or data.get("stations") or []
    if not isinstance(raw_stops, list) or not raw_stops:
        return None

    stops: list[StopSchedule] = []
    for idx, st in enumerate(raw_stops):
        if not isinstance(st, dict):
            continue
        # RailRadar /v1/trains/{num} nests {"station": {"code": ..., "name": ...}} and sets isHalt
        if st.get("isHalt") is False:
            continue
        st_obj = st.get("station") if isinstance(st.get("station"), dict) else {}
        code = str(
            st_obj.get("code")
            or st.get("stationCode")
            or st.get("station_code")
            or st.get("code")
            or ""
        ).strip().upper()
        if not code:
            continue
        name = str(
            st_obj.get("name")
            or st.get("stationName")
            or st.get("station_name")
            or st.get("name")
            or code
        )
        raw_day = st.get("arrivalDay") or st.get("departureDay") or st.get("day")
        if raw_day is not None:
            zero_day = max(0, int(raw_day) - 1)
        else:
            zero_day = int(st.get("dayOffset", st.get("day_offset", 0)) or 0)
        arr = _parse_hhmm(
            st.get("arrival") or st.get("arrivalTime") or st.get("arrival_time") or st.get("arrTime") or st.get("arr")
        )
        dep = _parse_hhmm(
            st.get("departure") or st.get("departureTime") or st.get("departure_time") or st.get("depTime") or st.get("dep")
        )
        dist = int(round(float(st.get("distanceKm", st.get("distance", idx * 50)) or 0)))
        plat = st.get("platform")
        stops.append(StopSchedule(code, name, zero_day, arr, dep, dist, str(plat) if plat else None))

    if not stops:
        return None

    train_meta = data.get("train") if isinstance(data.get("train"), dict) else {}
    tname = str(
        train_meta.get("name")
        or data.get("trainName")
        or data.get("train_name")
        or f"Train {train_number}"
    )
    raw_days = train_meta.get("runDays") or data.get("runDays") or []
    op_days = tuple(
        _DAY_MAP[str(d).strip().lower()[:3]]
        for d in raw_days
        if str(d).strip().lower()[:3] in _DAY_MAP
    ) or (0, 1, 2, 3, 4, 5, 6)

    tt = TrainTimetable(
        train_number=train_number.strip(),
        train_name=tname,
        operating_days=op_days,
        timetable_version="railradar-v1",
        stops=tuple(stops),
    )
    DEMO_TIMETABLES[tt.train_number] = tt
    return tt


def validate_leg(
    train_number: str,
    from_station: str,
    to_station: str,
    travel_date_at_from_station: date,
) -> tuple[TrainTimetable, date, StopSchedule, StopSchedule]:
    """Validate train existence, operating day, stop presence, and stop ordering."""
    tt = get_timetable(train_number)
    if tt is None:
        raise ValueError(f"Train {train_number} not found in verified timetable.")

    from_idx = tt.stop_index(from_station)
    to_idx = tt.stop_index(to_station)
    if from_idx == -1:
        raise ValueError(f"Train {train_number} does not serve station {from_station}.")
    if to_idx == -1:
        raise ValueError(f"Train {train_number} does not serve station {to_station}.")
    if from_idx >= to_idx:
        raise ValueError(
            f"Invalid station order for train {train_number}: "
            f"{from_station} (stop #{from_idx + 1}) does not precede {to_station} (stop #{to_idx + 1})."
        )

    from_stop = tt.stops[from_idx]
    to_stop = tt.stops[to_idx]
    origin_date = resolve_origin_date(travel_date_at_from_station, from_stop.day_offset)
    if origin_date.weekday() not in tt.operating_days:
        raise ValueError(
            f"Train {train_number} does not operate for origin date {origin_date.isoformat()}."
        )
    return tt, origin_date, from_stop, to_stop


def find_candidate_alternatives(
    interchange_stations: list[str],
    destination_station: str,
    earliest_boarding_dt: datetime,
) -> list[tuple[TrainTimetable, date, StopSchedule, StopSchedule, datetime, datetime]]:
    """Find later verified services from interchange (or nearby stations) to destination."""
    results: list[tuple[TrainTimetable, date, StopSchedule, StopSchedule, datetime, datetime]] = []
    dest = destination_station.strip().upper()
    origins = [s.strip().upper() for s in interchange_stations]

    for tt in DEMO_TIMETABLES.values():
        dest_idx = tt.stop_index(dest)
        if dest_idx == -1:
            continue
        for origin_code in origins:
            orig_idx = tt.stop_index(origin_code)
            if orig_idx == -1 or orig_idx >= dest_idx:
                continue
            orig_stop = tt.stops[orig_idx]
            dest_stop = tt.stops[dest_idx]
            if orig_stop.dep_time is None or dest_stop.arr_time is None:
                continue

            # Check base date and +1 day to handle post-midnight departures
            base_date = earliest_boarding_dt.astimezone(IST).date()
            for delta_days in (0, 1):
                candidate_station_date = base_date + timedelta(days=delta_days)
                origin_date = resolve_origin_date(candidate_station_date, orig_stop.day_offset)
                if origin_date.weekday() not in tt.operating_days:
                    continue
                dep_dt = scheduled_datetime(origin_date, orig_stop.day_offset, orig_stop.dep_time)
                arr_dt = scheduled_datetime(origin_date, dest_stop.day_offset, dest_stop.arr_time)
                if dep_dt >= earliest_boarding_dt:
                    results.append((tt, origin_date, orig_stop, dest_stop, dep_dt, arr_dt))
    return results
