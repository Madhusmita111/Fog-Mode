"""Deterministic Connection-Risk Decision Engine & 5-Layer Reliability Gate (Report 1 Section 3 & 4)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from fog_mode.contracts import (
    AlternativeService,
    ConnectionStatus,
    DataQuality,
    JourneyRecord,
    NormalizedTrainUpdate,
    RiskResult,
    TimingBasis,
    TrainStatus,
)
from fog_mode.timetable import IST, find_candidate_alternatives, get_timetable

FRESHNESS_THRESHOLD_MIN = 15.0
PROVIDER_CONFLICT_MIN = 7
SUDDEN_JUMP_MIN = 20


def classify_slack(slack_min: float) -> ConnectionStatus:
    """Deterministic thresholds from Report 1 Section 4."""
    if slack_min > 20.0:
        return ConnectionStatus.SAFE
    if slack_min > 10.0:
        return ConnectionStatus.WATCH
    if slack_min >= 0.0:
        return ConnectionStatus.AT_RISK
    return ConnectionStatus.LIKELY_MISSED


def recommend_alternatives(
    journey: JourneyRecord,
    earliest_arrival_at_interchange: datetime,
) -> list[AlternativeService]:
    """Search verified timetables for later trains after interchange + buffer + margin."""
    earliest_boarding = earliest_arrival_at_interchange + timedelta(
        minutes=journey.transfer_buffer_min + journey.safety_margin_min
    )
    candidates = find_candidate_alternatives(
        interchange_stations=[journey.interchange_station],
        destination_station=journey.destination_station,
        earliest_boarding_dt=earliest_boarding,
    )
    items: list[AlternativeService] = []
    seen_trains: set[str] = set()
    for tt, _orig, orig_stop, dest_stop, dep_dt, arr_dt in sorted(candidates, key=lambda c: c[5]):
        if tt.train_number == journey.train2_number:
            continue
        if tt.train_number in seen_trains:
            continue
        seen_trains.add(tt.train_number)
        items.append(
            AlternativeService(
                train_number=tt.train_number,
                train_name=tt.train_name,
                from_station=orig_stop.station_code,
                to_station=dest_stop.station_code,
                scheduled_departure=dep_dt,
                scheduled_arrival=arr_dt,
            )
        )
    return items[:4]


def evaluate_connection_risk(
    journey: JourneyRecord,
    t1_primary: Optional[NormalizedTrainUpdate],
    t1_secondary: Optional[NormalizedTrainUpdate] = None,
    t1_history: Optional[list[NormalizedTrainUpdate]] = None,
    t2_update: Optional[NormalizedTrainUpdate] = None,
    now: Optional[datetime] = None,
    freshness_limit_min: float = FRESHNESS_THRESHOLD_MIN,
) -> RiskResult:
    """Evaluate connection risk deterministically with Report 1's 5-layer quality gate."""
    eval_now = now or datetime.now(tz=IST)
    reasons: list[str] = []

    connecting_dep = journey.train2_scheduled_departure
    if t2_update is not None and t2_update.status == TrainStatus.RESCHEDULED and t2_update.delay_min > 0:
        connecting_dep = journey.train2_scheduled_departure + timedelta(minutes=t2_update.delay_min)
        reasons.append(f"connecting_train_rescheduled_+{t2_update.delay_min}m")
    elif t2_update is not None and t2_update.delay_min > 0:
        connecting_dep = journey.train2_scheduled_departure + timedelta(minutes=t2_update.delay_min)
        reasons.append(f"connecting_train_delayed_+{t2_update.delay_min}m")

    # Confirmed cancellation overrides everything
    if t1_primary and t1_primary.status == TrainStatus.CANCELLED:
        reasons.append("incoming_train_cancelled")
        return RiskResult(
            journey_id=journey.journey_id,
            evaluated_at=eval_now,
            status=ConnectionStatus.LIKELY_MISSED,
            data_quality=DataQuality.GOOD,
            slack_minutes=-999.0,
            incoming_eta=None,
            connecting_departure=connecting_dep,
            transfer_buffer_min=journey.transfer_buffer_min,
            safety_margin_min=journey.safety_margin_min,
            data_age_min=0.0,
            provenance=t1_primary.timing_basis.value.lower(),
            source=t1_primary.source,
            reasons=reasons,
            explanation=f"Train {journey.train1_number} is cancelled.",
            alternatives=recommend_alternatives(journey, eval_now),
        )

    if t2_update and t2_update.status == TrainStatus.CANCELLED:
        reasons.append("connecting_train_cancelled")
        return RiskResult(
            journey_id=journey.journey_id,
            evaluated_at=eval_now,
            status=ConnectionStatus.LIKELY_MISSED,
            data_quality=DataQuality.GOOD,
            slack_minutes=-999.0,
            incoming_eta=journey.train1_scheduled_arrival,
            connecting_departure=connecting_dep,
            transfer_buffer_min=journey.transfer_buffer_min,
            safety_margin_min=journey.safety_margin_min,
            data_age_min=0.0,
            provenance=t2_update.timing_basis.value.lower(),
            source=t2_update.source,
            reasons=reasons,
            explanation=f"Connecting train {journey.train2_number} is cancelled.",
            alternatives=recommend_alternatives(journey, journey.train1_scheduled_arrival),
        )

    # Layer 5: Fail safely if no observation is available
    if t1_primary is None:
        reasons.append("no_live_observation_available")
        return RiskResult(
            journey_id=journey.journey_id,
            evaluated_at=eval_now,
            status=ConnectionStatus.UNCERTAIN,
            data_quality=DataQuality.UNAVAILABLE,
            slack_minutes=None,
            incoming_eta=None,
            connecting_departure=connecting_dep,
            transfer_buffer_min=journey.transfer_buffer_min,
            safety_margin_min=journey.safety_margin_min,
            data_age_min=None,
            provenance="unavailable",
            source="none",
            reasons=reasons,
            explanation="No trustworthy live status is available from RailRadar or RailCore yet.",
        )

    # Layer 1: Validate train instance, delay plausibility, and route sequence
    quality = DataQuality.GOOD
    if t1_primary.delay_min < -30 or t1_primary.delay_min > 1440:
        reasons.append("implausible_delay_value")
        quality = DataQuality.DEGRADED

    passed_interchange = False
    tt = get_timetable(journey.train1_number)
    if tt is not None:
        last_idx = tt.stop_index(t1_primary.last_station)
        inter_idx = tt.stop_index(journey.interchange_station)
        if last_idx == -1:
            reasons.append(f"station_{t1_primary.last_station}_not_on_route")
            quality = DataQuality.DEGRADED
        elif inter_idx != -1 and last_idx > inter_idx:
            passed_interchange = True
            reasons.append("train_already_passed_interchange")

    # Layer 2: Freshness check (never declare Safe from stale data!)
    age_min = round(max(0.0, (eval_now - t1_primary.observed_at).total_seconds() / 60.0), 1)
    if age_min > freshness_limit_min:
        quality = DataQuality.STALE
        reasons.append(f"stale_update_{int(round(age_min))}m_old")

    # Provenance check
    if not t1_primary.is_live and t1_primary.status != TrainStatus.ARRIVED:
        if quality == DataQuality.GOOD:
            quality = DataQuality.DEGRADED
        reasons.append("live_tracking_inactive")

    if t1_primary.timing_basis in (TimingBasis.ESTIMATED, TimingBasis.SCHEDULED) and t1_primary.source == "railcore":
        if quality == DataQuality.GOOD:
            quality = DataQuality.DEGRADED
        reasons.append("fallback_railcore_estimate")

    # Trend / sudden ETA jump detection across last 5-10 prior observations
    eta_drift: Optional[int] = None
    if t1_history:
        prior_obs = [o for o in t1_history if o.observed_at < t1_primary.observed_at]
        if prior_obs:
            prev_obs = prior_obs[-1]
            eta_drift = t1_primary.delay_min - prev_obs.delay_min
            if abs(eta_drift) >= SUDDEN_JUMP_MIN and "confirmed" not in t1_primary.flags:
                if quality == DataQuality.GOOD:
                    quality = DataQuality.DEGRADED
                reasons.append(f"sudden_delay_jump_{eta_drift:+d}m")
        newest_obs = t1_history[-1]
        if t1_primary.observed_at < newest_obs.observed_at:
            quality = DataQuality.STALE
            reasons.append("out_of_order_observation")

    if "suspicious_jump" in t1_primary.flags:
        if quality == DataQuality.GOOD:
            quality = DataQuality.DEGRADED
        reasons.append("flagged_suspicious_jump")

    # Layer 3: Multi-source conflict check — NEVER average conflicting ETAs/delays!
    if t1_secondary is not None:
        diff = abs(t1_primary.delay_min - t1_secondary.delay_min)
        if diff >= PROVIDER_CONFLICT_MIN or (
            t1_primary.last_station != t1_secondary.last_station and diff >= 5
        ):
            quality = DataQuality.CONFLICT
            reasons.append(
                f"provider_conflict_railradar_{t1_primary.delay_min}m_vs_railcore_{t1_secondary.delay_min}m"
            )

    # Calculate incoming arrival at interchange (prefer explicit interchange_eta if present)
    if t1_primary.interchange_eta is not None:
        incoming_eta = t1_primary.interchange_eta
    else:
        incoming_eta = journey.train1_scheduled_arrival + timedelta(minutes=t1_primary.delay_min)
        reasons.append("eta_projected_from_current_delay")

    # Deterministic Slack = Connecting departure − Incoming arrival − Transfer time − Safety margin
    raw_gap_min = (connecting_dep - incoming_eta).total_seconds() / 60.0
    slack_min = round(raw_gap_min - journey.transfer_buffer_min - journey.safety_margin_min, 1)

    # Determine final ConnectionStatus
    if eval_now >= connecting_dep and (slack_min < 0 or not passed_interchange):
        status = ConnectionStatus.MISSED
        reasons.append("connecting_departure_passed")
    elif quality != DataQuality.GOOD:
        # Design principle: stale, missing, or contradictory data -> Uncertain (never Safe!)
        status = ConnectionStatus.UNCERTAIN
    else:
        status = classify_slack(slack_min)

    # Lookup next suitable services when connection is at risk, likely missed, or missed
    alternatives: list[AlternativeService] = []
    if status in (ConnectionStatus.AT_RISK, ConnectionStatus.LIKELY_MISSED, ConnectionStatus.MISSED):
        alternatives = recommend_alternatives(journey, incoming_eta)
        if not alternatives:
            reasons.append("no_verified_alternative_in_timetable")

    eta_str = incoming_eta.astimezone(IST).strftime("%I:%M %p")
    dep_str = connecting_dep.astimezone(IST).strftime("%I:%M %p")
    if status == ConnectionStatus.UNCERTAIN:
        explanation = (
            f"Connection marked Uncertain ({quality.value.lower()} data, last update {age_min}m ago "
            f"via {t1_primary.source}). Projected arrival {eta_str} vs departure {dep_str} "
            f"(estimated slack {slack_min:+.1f} min); verify at station."
        )
    else:
        explanation = (
            f"Incoming train projected at {eta_str} ({t1_primary.delay_min:+d}m delay, "
            f"{t1_primary.timing_basis.value.lower()} via {t1_primary.source}, updated {age_min}m ago). "
            f"Connecting train departs {dep_str}. After {journey.transfer_buffer_min}m transfer "
            f"+ {journey.safety_margin_min}m safety margin, slack is {slack_min:+.1f} min."
        )

    return RiskResult(
        journey_id=journey.journey_id,
        evaluated_at=eval_now,
        status=status,
        data_quality=quality,
        slack_minutes=slack_min,
        incoming_eta=incoming_eta,
        connecting_departure=connecting_dep,
        transfer_buffer_min=journey.transfer_buffer_min,
        safety_margin_min=journey.safety_margin_min,
        data_age_min=age_min,
        provenance=t1_primary.timing_basis.value.lower(),
        source=t1_primary.source,
        passed_interchange=passed_interchange,
        eta_drift_min=eta_drift,
        reasons=reasons,
        explanation=explanation,
        alternatives=alternatives,
    )
