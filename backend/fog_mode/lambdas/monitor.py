"""Scheduled EventBridge Monitoring Worker Lambda (Report 1 Section 2 & 4)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Optional

from fog_mode.alerts.policy import decide_alert_intent
from fog_mode.config import Settings, get_settings
from fog_mode.lambdas.aws_clients import get_sns_client
from fog_mode.lambdas.dispatcher import dispatch_pending_alerts
from fog_mode.providers import CompositeTrainProvider, RailCoreProvider, RailRadarProvider
from fog_mode.risk_engine import evaluate_connection_risk
from fog_mode.store.dynamo import DynamoStore
from fog_mode.timetable import IST


def build_live_provider(settings: Settings) -> CompositeTrainProvider:
    primary = (
        RailRadarProvider(settings.railradar_api_key, settings.railradar_base_url)
        if settings.railradar_api_key
        else None
    )
    secondary = (
        RailCoreProvider(settings.railcore_api_key, settings.railcore_base_url)
        if settings.railcore_api_key
        else None
    )
    return CompositeTrainProvider(primary=primary, secondary=secondary)


def evaluate_and_persist_journey(
    journey_id: str,
    db: DynamoStore,
    cfg: Settings,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Evaluate a single journey deterministically, persist state + AlertOutbox atomically."""
    journey = db.get_journey(journey_id)
    if journey is None:
        return {"journey_id": journey_id, "status": "not_found"}

    eval_now = now or datetime.now(tz=IST)
    t1_primary, t1_secondary = db.get_train_run(journey.train1_run_id)
    t2_primary, _ = db.get_train_run(journey.train2_run_id)
    t1_history = db.get_recent_observations(journey.train1_run_id, limit=10)

    result = evaluate_connection_risk(
        journey=journey,
        t1_primary=t1_primary,
        t1_secondary=t1_secondary,
        t1_history=t1_history,
        t2_update=t2_primary,
        now=eval_now,
    )
    alert_intent = decide_alert_intent(
        prev_journey=journey,
        result=result,
        now=eval_now,
        reminder_interval_min=cfg.alert_cooldown_minutes,
    )
    updated_journey = db.commit_risk_and_outbox(
        journey=journey,
        result=result,
        alert_intent=alert_intent,
    )
    return {
        "journey": updated_journey,
        "result": result,
        "alert_intent": alert_intent,
    }


def monitor_handler(
    event: dict[str, Any],
    context: Any = None,
    store: Optional[DynamoStore] = None,
    provider: Optional[CompositeTrainProvider] = None,
    sns_client: Any = None,
    settings: Optional[Settings] = None,
) -> dict[str, Any]:
    """EventBridge-scheduled Monitoring Lambda: poll active train runs, evaluate risk, publish SNS."""
    cfg = settings or get_settings()
    db = store or DynamoStore(cfg)
    comp = provider or build_live_provider(cfg)
    sns = sns_client or get_sns_client(cfg)
    now = datetime.now(tz=IST)

    active_journeys = db.list_active_journeys()
    polled_runs: set[str] = set()
    poll_errors: list[str] = []

    for j in active_journeys:
        if j.train1_run_id not in polled_runs and (comp.primary is not None or comp.secondary is not None):
            polled_runs.add(j.train1_run_id)
            t1_num, t1_orig = j.train1_run_id.split("#", 1)
            fetch_res = comp.fetch_with_fallback(
                train_number=t1_num,
                origin_date=date.fromisoformat(t1_orig),
                interchange_station=j.interchange_station,
                now=now,
            )
            poll_errors.extend(fetch_res.errors)
            if fetch_res.primary is not None:
                db.save_train_observation(
                    update=fetch_res.primary,
                    next_poll_at=now + timedelta(minutes=2),
                    secondary=fetch_res.secondary,
                )

    evaluated = 0
    alerts_queued = 0
    for j in active_journeys:
        outcome = evaluate_and_persist_journey(j.journey_id, db=db, cfg=cfg, now=now)
        if outcome.get("status") != "not_found":
            evaluated += 1
            if outcome.get("alert_intent") is not None:
                alerts_queued += 1

    dispatch_res = dispatch_pending_alerts(db=db, sns_client=sns, cfg=cfg)
    return {
        "checked_at": now.isoformat(),
        "active_journeys": len(active_journeys),
        "runs_polled": len(polled_runs),
        "evaluated": evaluated,
        "alerts_queued": alerts_queued,
        "sns_dispatch": dispatch_res,
        "poll_errors": poll_errors,
    }
