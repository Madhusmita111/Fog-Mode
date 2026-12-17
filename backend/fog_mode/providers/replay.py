"""Deterministic Replay Simulator covering all 9 required demo scenarios (Report 1 Section 7)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Optional

from fog_mode.contracts import NormalizedTrainUpdate, PlatformInfo, TimingBasis, TrainStatus
from fog_mode.timetable import IST, make_run_id


@dataclass(frozen=True)
class ReplayFrame:
    """Single deterministic replay observation."""

    step: int
    label: str
    clock_offset_min: int
    train1_station: str
    train1_delay_min: int
    train1_age_min: int = 2
    train1_status: TrainStatus = TrainStatus.RUNNING
    train1_basis: TimingBasis = TimingBasis.PREDICTED
    train1_source: str = "railradar"
    train1_flags: tuple[str, ...] = ()
    train1_unavailable: bool = False
    secondary_delay_min: Optional[int] = None
    train2_delay_min: int = 0
    train2_status: TrainStatus = TrainStatus.RUNNING


@dataclass(frozen=True)
class ReplayScenario:
    """Named scenario directly matching Report 1 Section 7 table."""

    scenario_id: str
    title: str
    description: str
    train1_number: str
    train1_boarding: str
    interchange_station: str
    train2_number: str
    destination: str
    transfer_buffer_min: int
    safety_margin_min: int
    frames: tuple[ReplayFrame, ...]


REPLAY_SCENARIOS: dict[str, ReplayScenario] = {
    "creeping_delay": ReplayScenario(
        scenario_id="creeping_delay",
        title="12919 Malwa Express — Safe → Watch → At Risk → Likely Missed",
        description="On-time start (+0m, Safe) followed by creeping fog delay (+28m Watch, +45m At Risk, +55m Likely Missed) with deduplicated SNS alerts.",
        train1_number="12919",
        train1_boarding="INDB",
        interchange_station="BINA",
        train2_number="12138",
        destination="BPL",
        transfer_buffer_min=10,
        safety_margin_min=5,
        frames=(
            ReplayFrame(0, "On time leaving Bhopal (+0m -> Safe)", -120, "BPL", 0, train1_age_min=2),
            ReplayFrame(1, "Fog slows train (+15m -> Safe)", -95, "BPL", 15, train1_age_min=2),
            ReplayFrame(2, "Delay grows to +28m near Vidisha (Watch)", -70, "VGLJ", 28, train1_age_min=2),
            ReplayFrame(3, "Delay hits +45m — Slack 0m (At Risk -> SNS)", -30, "VGLJ", 45, train1_age_min=2),
            ReplayFrame(4, "Same +45m persists (Deduplicated — no repeat SNS)", -20, "VGLJ", 45, train1_age_min=2),
            ReplayFrame(5, "Outer signal hold +55m (Likely Missed -> Backup 12156)", -10, "BINA", 55, train1_age_min=1),
        ),
    ),
    "stale_feed": ReplayScenario(
        scenario_id="stale_feed",
        title="RailRadar Returns Stale Data → Never Declare Safe",
        description="Train appears +5m late, then updates stall for 24 minutes. Fog Mode refuses to say Safe and marks Uncertain with update age.",
        train1_number="12919",
        train1_boarding="INDB",
        interchange_station="BINA",
        train2_number="12138",
        destination="BPL",
        transfer_buffer_min=10,
        safety_margin_min=5,
        frames=(
            ReplayFrame(0, "Fresh update (+5m -> Safe)", -60, "BPL", 5, train1_age_min=2),
            ReplayFrame(1, "Update is 24m old -> Uncertain", -25, "VGLJ", 5, train1_age_min=24),
        ),
    ),
    "sudden_jump": ReplayScenario(
        scenario_id="sudden_jump",
        title="ETA Suddenly Jumps (+32m Spike)",
        description="Sudden uncorroborated +32m delay jump is flagged by trend history and held as Uncertain until confirmed.",
        train1_number="12919",
        train1_boarding="INDB",
        interchange_station="BINA",
        train2_number="12138",
        destination="BPL",
        transfer_buffer_min=10,
        safety_margin_min=5,
        frames=(
            ReplayFrame(0, "Steady running (+8m -> Safe)", -65, "BPL", 8, train1_age_min=2),
            ReplayFrame(1, "Sudden jump to +40m -> Flagged Uncertain", -45, "VGLJ", 40, train1_age_min=1),
            ReplayFrame(2, "Confirmed +40m on next check -> At Risk", -35, "VGLJ", 40, train1_age_min=1, train1_flags=("confirmed",)),
        ),
    ),
    "provider_outage_fallback": ReplayScenario(
        scenario_id="provider_outage_fallback",
        title="RailRadar Fails → RailCore Fallback → Total Outage",
        description="When RailRadar fails, Fog Mode falls back to RailCore; if both fail, it retains last observation and marks Uncertain.",
        train1_number="12919",
        train1_boarding="INDB",
        interchange_station="BINA",
        train2_number="12138",
        destination="BPL",
        transfer_buffer_min=10,
        safety_margin_min=5,
        frames=(
            ReplayFrame(0, "RailRadar healthy (+10m -> Safe)", -70, "BPL", 10, train1_age_min=2),
            ReplayFrame(1, "RailRadar fails -> RailCore fallback (+35m)", -35, "VGLJ", 35, train1_age_min=3, train1_source="railcore", train1_basis=TimingBasis.ESTIMATED),
            ReplayFrame(2, "Both providers unavailable -> Uncertain", -20, "VGLJ", 35, train1_unavailable=True),
        ),
    ),
    "provider_conflict": ReplayScenario(
        scenario_id="provider_conflict",
        title="RailRadar vs RailCore Disagree Materially",
        description="RailRadar reports +22m while RailCore reports +38m (16m apart). Fog Mode refuses to average them and marks Uncertain.",
        train1_number="12919",
        train1_boarding="INDB",
        interchange_station="BINA",
        train2_number="12138",
        destination="BPL",
        transfer_buffer_min=10,
        safety_margin_min=5,
        frames=(
            ReplayFrame(0, "Providers agree (+12m vs +13m -> Safe)", -60, "VGLJ", 12, secondary_delay_min=13),
            ReplayFrame(1, "Providers conflict (22m vs 38m -> Uncertain)", -30, "BINA", 22, secondary_delay_min=38),
        ),
    ),
    "missed_connection": ReplayScenario(
        scenario_id="missed_connection",
        title="Connection Missed + Next Verified Service",
        description="Train 12919 delayed +75m; 12138 departs Bina at 20:30. Marks Missed and recommends verified 12156 / 11078.",
        train1_number="12919",
        train1_boarding="INDB",
        interchange_station="BINA",
        train2_number="12138",
        destination="BPL",
        transfer_buffer_min=10,
        safety_margin_min=5,
        frames=(
            ReplayFrame(0, "Heavy fog delay (+55m -> Likely Missed)", -30, "VGLJ", 55),
            ReplayFrame(1, "20:30 passed -> Missed + Next Trains", +65, "BINA", 75),
        ),
    ),
}


class ReplayProvider:
    """Produces deterministic NormalizedTrainUpdate records for a scenario frame."""

    name = "replay"

    def __init__(self, scenario_id: str = "creeping_delay", step: int = 0) -> None:
        if scenario_id not in REPLAY_SCENARIOS:
            raise KeyError(f"Unknown replay scenario: {scenario_id}")
        self.scenario = REPLAY_SCENARIOS[scenario_id]
        self.step = max(0, min(step, len(self.scenario.frames) - 1))

    def current_frame(self) -> ReplayFrame:
        return self.scenario.frames[self.step]

    def build_updates(
        self,
        train1_origin_date: date,
        train2_origin_date: date,
        scheduled_t1_arrival: datetime,
    ) -> tuple[Optional[NormalizedTrainUpdate], Optional[NormalizedTrainUpdate], Optional[NormalizedTrainUpdate], datetime]:
        frame = self.current_frame()
        eval_now = scheduled_t1_arrival + timedelta(minutes=frame.clock_offset_min)

        t1_primary: Optional[NormalizedTrainUpdate] = None
        t1_secondary: Optional[NormalizedTrainUpdate] = None

        if not frame.train1_unavailable:
            t1_primary = NormalizedTrainUpdate(
                run_id=make_run_id(self.scenario.train1_number, train1_origin_date),
                train_number=self.scenario.train1_number,
                origin_date=train1_origin_date,
                observed_at=eval_now - timedelta(minutes=frame.train1_age_min),
                fetched_at=eval_now,
                source=frame.train1_source,
                schema_version=1,
                last_station=frame.train1_station,
                delay_min=frame.train1_delay_min,
                status=frame.train1_status,
                timing_basis=frame.train1_basis,
                is_live=True,
                interchange_eta=scheduled_t1_arrival + timedelta(minutes=frame.train1_delay_min),
                platform=PlatformInfo(station=self.scenario.interchange_station, number="4"),
                flags=list(frame.train1_flags),
            )

        if frame.secondary_delay_min is not None:
            t1_secondary = NormalizedTrainUpdate(
                run_id=make_run_id(self.scenario.train1_number, train1_origin_date),
                train_number=self.scenario.train1_number,
                origin_date=train1_origin_date,
                observed_at=eval_now - timedelta(minutes=frame.train1_age_min),
                fetched_at=eval_now,
                source="railcore",
                schema_version=1,
                last_station=frame.train1_station,
                delay_min=frame.secondary_delay_min,
                status=frame.train1_status,
                timing_basis=TimingBasis.ESTIMATED,
                is_live=True,
                interchange_eta=scheduled_t1_arrival + timedelta(minutes=frame.secondary_delay_min),
            )

        t2_update = NormalizedTrainUpdate(
            run_id=make_run_id(self.scenario.train2_number, train2_origin_date),
            train_number=self.scenario.train2_number,
            origin_date=train2_origin_date,
            observed_at=eval_now - timedelta(minutes=3),
            fetched_at=eval_now,
            source="railradar",
            schema_version=1,
            last_station=self.scenario.interchange_station,
            delay_min=frame.train2_delay_min,
            status=frame.train2_status,
            timing_basis=TimingBasis.PREDICTED,
            is_live=True,
        )
        return t1_primary, t1_secondary, t2_update, eval_now
