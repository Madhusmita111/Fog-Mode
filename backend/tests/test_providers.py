"""Tests for RailRadar v1 & RailCore v1 normalization and composite fallback."""

from __future__ import annotations

from datetime import date

from fog_mode.providers.base import CompositeTrainProvider
from fog_mode.providers.railcore import normalize_railcore_payload
from fog_mode.providers.railradar import normalize_railradar_payload
from fog_mode.timetable import register_railradar_timetable


def test_railradar_v1_normalization_and_timetable_registration() -> None:
    tt_payload = {
        "success": True,
        "data": {
            "train": {"number": "12014", "name": "Amritsar - NDLS Shatabdi", "runDays": ["mon", "tue", "wed"]},
            "route": [
                {"station": {"code": "PGW", "name": "Phagwara"}, "isHalt": True, "departure": "06:10", "departureDay": 1, "distance": 99},
                {"station": {"code": "MOW", "name": "Mananwala"}, "isHalt": False, "arrival": "06:20", "arrivalDay": 1, "distance": 110},
                {"station": {"code": "NDLS", "name": "New Delhi"}, "isHalt": True, "arrival": "11:05", "arrivalDay": 1, "distance": 448},
            ],
        },
    }
    tt = register_railradar_timetable("12014", tt_payload)
    assert tt is not None
    assert tt.stop_index("MOW") == -1  # non-halt excluded
    assert tt.stop_index("PGW") == 0
    assert tt.stop_index("NDLS") == 1

    live_payload = {
        "success": True,
        "data": {
            "trainNumber": "12919",
            "lastUpdatedAt": "2026-12-17T20:05:12+05:30",
            "isLive": True,
            "status": "running",
            "currentLocation": {"stationCode": "VGLJ", "speedKmh": 78.5},
            "nextHalt": {"stationCode": "BINA"},
            "delayMinutes": 22,
            "route": [
                {
                    "stationCode": "BINA",
                    "predictedArrival": "2026-12-17T19:52:00+05:30",
                    "provenance": "predicted",
                    "platform": "4",
                }
            ],
        },
    }
    upd = normalize_railradar_payload(live_payload, "12919", date(2026, 12, 17), "BINA")
    assert upd is not None
    assert upd.delay_min == 22
    assert upd.speed_kmh == 78.5
    assert upd.last_station == "VGLJ"
    assert upd.next_station == "BINA"
    assert upd.platform is not None and upd.platform.number == "4"
    assert upd.interchange_eta is not None


def test_railcore_v1_normalization_and_fallback() -> None:
    class FailingPrimary:
        name = "railradar"

        def fetch_train_status(self, train_number, origin_date, interchange_station=None, authoritative_refresh=False):
            raise RuntimeError("503 Unavailable")

    class WorkingSecondary:
        name = "railcore"

        def fetch_train_status(self, train_number, origin_date, interchange_station=None, authoritative_refresh=False):
            raw = {
                "success": True,
                "data": {
                    "train_number": "12919",
                    "last_reported_at": "2026-12-17T20:04:47+05:30",
                    "current_station_code": "BINA",
                    "next_station_code": "JHS",
                    "delay_minutes": 29,
                    "speed_kmph": 53,
                    "status": "RUNNING",
                },
            }
            return normalize_railcore_payload(raw, train_number, origin_date, interchange_station), raw

    comp = CompositeTrainProvider(primary=FailingPrimary(), secondary=WorkingSecondary())
    res = comp.fetch_with_fallback("12919", date(2026, 12, 17), "BINA")
    assert res.primary is not None
    assert res.primary.source == "railcore"
    assert res.primary.delay_min == 29
    assert res.primary.speed_kmh == 53.0
