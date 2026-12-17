"""Unit tests for Fog Mode Deterministic Risk Engine and 5-Layer Quality Gate (Report 1)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from fog_mode.contracts import (
    ConnectionStatus,
    DataQuality,
    JourneyRecord,
    NormalizedTrainUpdate,
    TimingBasis,
    TrainStatus,
)
from fog_mode.risk_engine import classify_slack, evaluate_connection_risk
from fog_mode.timetable import IST, make_run_id, resolve_origin_date, validate_leg


def _sample_journey(
    t1_arr_hour: int = 19,
    t1_arr_min: int = 30,
    t2_dep_hour: int = 20,
    t2_dep_min: int = 30,
    buffer_min: int = 10,
    margin_min: int = 5,
) -> JourneyRecord:
    d = date(2026, 12, 17)
    arr = datetime(2026, 12, 17, t1_arr_hour, t1_arr_min, tzinfo=IST)
    dep = datetime(2026, 12, 17, t2_dep_hour, t2_dep_min, tzinfo=IST)
    return JourneyRecord(
        journey_id="J-TEST01",
        user_id="tester",
        created_at=arr - timedelta(hours=3),
        updated_at=arr - timedelta(hours=3),
        train1_number="12919",
        train1_name="Malwa SF Express",
        train1_run_id=make_run_id("12919", d),
        train1_boarding_station="INDB",
        interchange_station="BINA",
        train1_scheduled_arrival=arr,
        train2_number="12138",
        train2_name="Punjab Mail",
        train2_run_id=make_run_id("12138", d),
        destination_station="BPL",
        train2_scheduled_departure=dep,
        transfer_buffer_min=buffer_min,
        safety_margin_min=margin_min,
        next_eval_at=arr - timedelta(hours=2),
    )


def _t1_update(
    delay_min: int,
    age_min: int = 2,
    station: str = "VGLJ",
    now: datetime | None = None,
    eta: datetime | None = None,
    flags: list[str] | None = None,
) -> NormalizedTrainUpdate:
    ref = now or datetime(2026, 12, 17, 19, 0, tzinfo=IST)
    return NormalizedTrainUpdate(
        run_id="12919#2026-12-17",
        train_number="12919",
        origin_date=date(2026, 12, 17),
        observed_at=ref - timedelta(minutes=age_min),
        fetched_at=ref,
        source="railradar",
        last_station=station,
        delay_min=delay_min,
        status=TrainStatus.RUNNING,
        timing_basis=TimingBasis.PREDICTED,
        is_live=True,
        interchange_eta=eta,
        flags=flags or [],
    )


def test_worked_example_slack_zero_is_at_risk() -> None:
    """Report 1 Section 4 worked example: 20:30 - 20:15 - 10 - 5 = 0 -> AT_RISK."""
    journey = _sample_journey()
    now = datetime(2026, 12, 17, 20, 5, tzinfo=IST)
    eta_815 = datetime(2026, 12, 17, 20, 15, tzinfo=IST)
    res = evaluate_connection_risk(journey, _t1_update(45, age_min=2, now=now, eta=eta_815), now=now)
    assert res.slack_minutes == 0.0
    assert res.status == ConnectionStatus.AT_RISK
    assert res.data_quality == DataQuality.GOOD


def test_deterministic_thresholds() -> None:
    assert classify_slack(25.0) == ConnectionStatus.SAFE
    assert classify_slack(15.0) == ConnectionStatus.WATCH
    assert classify_slack(10.0) == ConnectionStatus.AT_RISK
    assert classify_slack(0.0) == ConnectionStatus.AT_RISK
    assert classify_slack(-1.0) == ConnectionStatus.LIKELY_MISSED


def test_origin_date_rollover() -> None:
    orig = resolve_origin_date(date(2026, 12, 18), day_offset=1)
    assert orig == date(2026, 12, 17)
    tt, resolved, _, _ = validate_leg("12919", "AGC", "NDLS", date(2026, 12, 18))
    assert tt.train_number == "12919"
    assert resolved == date(2026, 12, 17)


def test_stale_and_unavailable_never_say_safe() -> None:
    journey = _sample_journey()
    now = datetime(2026, 12, 17, 19, 0, tzinfo=IST)

    # Even with 0 delay (45m slack), stale data > 15m -> UNCERTAIN
    stale = evaluate_connection_risk(journey, _t1_update(0, age_min=25, now=now), now=now)
    assert stale.data_quality == DataQuality.STALE
    assert stale.status == ConnectionStatus.UNCERTAIN

    # Unavailable -> UNCERTAIN
    unavail = evaluate_connection_risk(journey, None, now=now)
    assert unavail.data_quality == DataQuality.UNAVAILABLE
    assert unavail.status == ConnectionStatus.UNCERTAIN


def test_sudden_jump_and_provider_conflict_mark_uncertain() -> None:
    journey = _sample_journey()
    now = datetime(2026, 12, 17, 19, 0, tzinfo=IST)

    # Sudden +32m jump unconfirmed -> UNCERTAIN
    prev = _t1_update(8, age_min=10, now=now)
    jump = _t1_update(40, age_min=1, now=now)
    res_jump = evaluate_connection_risk(journey, jump, t1_history=[prev], now=now)
    assert res_jump.status == ConnectionStatus.UNCERTAIN
    assert any("sudden_delay_jump" in r for r in res_jump.reasons)

    # Provider conflict (22m vs 38m) -> NEVER averaged, marked CONFLICT -> UNCERTAIN
    p1 = _t1_update(22, age_min=1, station="BINA", now=now)
    p2 = p1.model_copy(update={"source": "railcore", "delay_min": 38})
    res_conf = evaluate_connection_risk(journey, p1, t1_secondary=p2, now=now)
    assert res_conf.data_quality == DataQuality.CONFLICT
    assert res_conf.status == ConnectionStatus.UNCERTAIN


def test_missed_connection_recommends_verified_alternatives() -> None:
    journey = _sample_journey()
    now = datetime(2026, 12, 17, 20, 45, tzinfo=IST)
    res = evaluate_connection_risk(journey, _t1_update(75, age_min=2, station="BINA", now=now), now=now)
    assert res.status == ConnectionStatus.MISSED
    assert len(res.alternatives) >= 1
    assert {a.train_number for a in res.alternatives} & {"12156", "11078"}
