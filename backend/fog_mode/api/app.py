"""FastAPI Passenger Application API (Report 1 Section 2 Hybrid Architecture)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from mangum import Mangum
from pydantic import BaseModel

from fog_mode.config import Settings, get_settings
from fog_mode.contracts import (
    ConnectionStatus,
    DataQuality,
    JourneyCreateRequest,
    JourneyRecord,
)
from fog_mode.lambdas.aws_clients import get_sns_client
from fog_mode.lambdas.dispatcher import dispatch_pending_alerts
from fog_mode.lambdas.monitor import build_live_provider, evaluate_and_persist_journey, monitor_handler
from fog_mode.providers.railradar import RailRadarProvider
from fog_mode.providers.replay import REPLAY_SCENARIOS, ReplayProvider
from fog_mode.risk_engine import recommend_alternatives
from fog_mode.store.dynamo import DynamoStore
from fog_mode.timetable import (
    DEMO_TIMETABLES,
    IST,
    STATION_PROFILES,
    get_timetable,
    make_run_id,
    register_railradar_timetable,
    scheduled_datetime,
    validate_leg,
)


class ScenarioRunRequest(BaseModel):
    """Request body for stepping through a Replay Simulator scenario."""

    step: int = 0
    journey_id: Optional[str] = None
    travel_date: Optional[date] = None


def create_app(
    store: Optional[DynamoStore] = None,
    settings: Optional[Settings] = None,
) -> FastAPI:
    """Create FastAPI application instance."""
    cfg = settings or get_settings()
    db = store or DynamoStore(cfg)

    app = FastAPI(
        title="Fog Mode API",
        version="0.2.0",
        description="Passenger connection protection through uncertainty-aware, event-driven alerts",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/")
    def root() -> dict[str, Any]:
        return {
            "service": "Fog Mode API",
            "version": cfg.model_version,
            "docs": "/docs",
            "health": "/health",
            "scenarios": "/scenarios",
            "frontend_ui": "http://localhost:5173/",
        }

    @app.get("/health")
    def health_check() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": cfg.model_version,
            "env": cfg.fog_mode_env,
            "provider_mode": cfg.provider_mode,
        }

    @app.get("/timetables")
    def list_timetables() -> dict[str, Any]:
        trains = [
            {
                "train_number": tt.train_number,
                "train_name": tt.train_name,
                "stops": [
                    {
                        "station_code": s.station_code,
                        "station_name": s.station_name,
                        "day_offset": s.day_offset,
                        "arr_time": s.arr_time.strftime("%H:%M") if s.arr_time else None,
                        "dep_time": s.dep_time.strftime("%H:%M") if s.dep_time else None,
                    }
                    for s in tt.stops
                ],
            }
            for tt in DEMO_TIMETABLES.values()
        ]
        stations = [
            {"code": sp.station_code, "name": sp.station_name, "city": sp.city}
            for sp in STATION_PROFILES.values()
        ]
        return {"trains": trains, "stations": stations}

    @app.post("/journeys", response_model=JourneyRecord, status_code=201)
    def create_journey(req: JourneyCreateRequest) -> JourneyRecord:
        if cfg.railradar_api_key:
            rr = RailRadarProvider(cfg.railradar_api_key, cfg.railradar_base_url)
            for tnum in (req.train1_number, req.train2_number):
                if get_timetable(tnum) is None:
                    raw_tt = rr.fetch_train_timetable(tnum)
                    if raw_tt:
                        register_railradar_timetable(tnum, raw_tt)

        def _parse_hhmm_dt(d: date, hhmm: Optional[str]) -> Optional[datetime]:
            if not hhmm:
                return None
            parts = hhmm.strip().split(":")
            if len(parts) < 2:
                raise HTTPException(status_code=400, detail=f"Invalid time '{hhmm}'; expected HH:MM.")
            return datetime(d.year, d.month, d.day, int(parts[0]), int(parts[1]), tzinfo=IST)

        if get_timetable(req.train1_number) is not None:
            try:
                tt1, orig1, _t1_board, t1_alight = validate_leg(
                    req.train1_number,
                    req.train1_boarding_station,
                    req.interchange_station,
                    req.train1_boarding_date,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if t1_alight.arr_time is None:
                raise HTTPException(status_code=400, detail="Train 1 has no arrival time at interchange.")
            t1_name = tt1.train_name
            t1_sched_arr = scheduled_datetime(orig1, t1_alight.day_offset, t1_alight.arr_time)
            t1_run_id = make_run_id(tt1.train_number, orig1)
        elif req.train1_scheduled_arrival_time:
            t1_name = f"Train {req.train1_number}"
            t1_sched_arr = _parse_hhmm_dt(req.train1_boarding_date, req.train1_scheduled_arrival_time)
            assert t1_sched_arr is not None
            orig1 = req.train1_boarding_date
            t1_run_id = make_run_id(req.train1_number, orig1)
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Train {req.train1_number} was not found on RailRadar or offline timetable. Enter Leg 1 Arrival (HH:MM) to continue.",
            )

        if get_timetable(req.train2_number) is not None:
            try:
                tt2, orig2, t2_board, _t2_dest = validate_leg(
                    req.train2_number,
                    req.interchange_station,
                    req.destination_station,
                    req.train2_boarding_date,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if t2_board.dep_time is None:
                raise HTTPException(status_code=400, detail="Train 2 has no departure time at interchange.")
            t2_name = tt2.train_name
            t2_sched_dep = scheduled_datetime(orig2, t2_board.day_offset, t2_board.dep_time)
            t2_run_id = make_run_id(tt2.train_number, orig2)
        elif req.train2_scheduled_departure_time:
            t2_name = f"Train {req.train2_number}"
            t2_sched_dep = _parse_hhmm_dt(req.train2_boarding_date, req.train2_scheduled_departure_time)
            assert t2_sched_dep is not None
            orig2 = req.train2_boarding_date
            t2_run_id = make_run_id(req.train2_number, orig2)
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Train {req.train2_number} was not found on RailRadar or offline timetable. Enter Leg 2 Dep. (HH:MM) to continue.",
            )

        now = datetime.now(tz=IST)
        journey_id = f"J-{uuid.uuid4().hex[:8].upper()}"

        journey = JourneyRecord(
            journey_id=journey_id,
            user_id=req.user_id,
            created_at=now,
            updated_at=now,
            train1_number=req.train1_number,
            train1_name=t1_name,
            train1_run_id=t1_run_id,
            train1_boarding_station=req.train1_boarding_station,
            interchange_station=req.interchange_station,
            train1_scheduled_arrival=t1_sched_arr,
            train2_number=req.train2_number,
            train2_name=t2_name,
            train2_run_id=t2_run_id,
            destination_station=req.destination_station,
            train2_scheduled_departure=t2_sched_dep,
            transfer_buffer_min=req.transfer_buffer_min,
            safety_margin_min=req.safety_margin_min,
            contact_email=req.contact_email,
            notify_on_watch=req.notify_on_watch,
            status=ConnectionStatus.UNCERTAIN,
            data_quality=DataQuality.UNAVAILABLE,
            reasons=["awaiting_first_poll"],
            explanation="Journey registered; running initial live check.",
            next_eval_at=now,
        )

        db.put_journey(journey)
        db.ensure_train_run(t1_run_id, req.train1_number, orig1.isoformat(), now)
        db.ensure_train_run(t2_run_id, req.train2_number, orig2.isoformat(), now)

        # Immediately perform first live poll + risk evaluation when configured
        if cfg.provider_mode in ("live", "hybrid") and (cfg.railradar_api_key or cfg.railcore_api_key):
            provider = build_live_provider(cfg)
            fetch_res = provider.fetch_with_fallback(
                train_number=req.train1_number,
                origin_date=orig1,
                interchange_station=req.interchange_station,
                now=now,
            )
            if fetch_res.primary is not None:
                db.save_train_observation(
                    update=fetch_res.primary,
                    next_poll_at=now + timedelta(minutes=2),
                    secondary=fetch_res.secondary,
                )
            outcome = evaluate_and_persist_journey(journey_id=journey_id, db=db, cfg=cfg, now=now)
            if outcome.get("journey"):
                journey = outcome["journey"]
            try:
                dispatch_pending_alerts(db=db, sns_client=get_sns_client(cfg), cfg=cfg)
            except Exception:
                pass

        return journey

    @app.get("/journeys", response_model=list[JourneyRecord])
    def list_journeys(user_id: Optional[str] = Query(default=None)) -> list[JourneyRecord]:
        return db.list_journeys(user_id=user_id)

    @app.get("/journeys/{journey_id}", response_model=JourneyRecord)
    def get_journey(journey_id: str) -> JourneyRecord:
        journey = db.get_journey(journey_id)
        if journey is None:
            raise HTTPException(status_code=404, detail="Journey not found")
        return journey

    @app.get("/journeys/{journey_id}/history")
    def get_journey_history(journey_id: str) -> dict[str, Any]:
        journey = db.get_journey(journey_id)
        if journey is None:
            raise HTTPException(status_code=404, detail="Journey not found")
        return {
            "journey_id": journey_id,
            "alerts": [a.model_dump(mode="json") for a in db.list_alerts(journey_id)],
            "predictions": [p.model_dump(mode="json") for p in db.list_predictions(journey_id)],
            "train1_observations": [
                o.model_dump(mode="json") for o in db.get_recent_observations(journey.train1_run_id, limit=10)
            ],
        }

    @app.get("/journeys/{journey_id}/alternatives")
    def get_journey_alternatives(journey_id: str) -> dict[str, Any]:
        journey = db.get_journey(journey_id)
        if journey is None:
            raise HTTPException(status_code=404, detail="Journey not found")
        alts = journey.alternatives or recommend_alternatives(journey, journey.incoming_eta or journey.train1_scheduled_arrival)
        return {"journey_id": journey_id, "alternatives": [a.model_dump(mode="json") for a in alts]}

    @app.post("/journeys/{journey_id}/evaluate")
    def evaluate_journey_now(journey_id: str, poll_live: bool = True) -> dict[str, Any]:
        journey = db.get_journey(journey_id)
        if journey is None:
            raise HTTPException(status_code=404, detail="Journey not found")

        now = datetime.now(tz=IST)
        poll_errors: list[str] = []
        if poll_live and (cfg.railradar_api_key or cfg.railcore_api_key):
            provider = build_live_provider(cfg)
            t1_num, t1_orig = journey.train1_run_id.split("#", 1)
            fetch_res = provider.fetch_with_fallback(
                train_number=t1_num,
                origin_date=date.fromisoformat(t1_orig),
                interchange_station=journey.interchange_station,
                now=now,
            )
            poll_errors = fetch_res.errors
            if fetch_res.primary is not None:
                db.save_train_observation(
                    update=fetch_res.primary,
                    next_poll_at=now + timedelta(minutes=2),
                    secondary=fetch_res.secondary,
                )

        outcome = evaluate_and_persist_journey(journey_id=journey_id, db=db, cfg=cfg, now=now)
        sns_res = dispatch_pending_alerts(db=db, sns_client=get_sns_client(cfg), cfg=cfg)
        return {
            "journey": outcome["journey"].model_dump(mode="json"),
            "risk_result": outcome["result"].model_dump(mode="json"),
            "alert_dispatched": outcome["alert_intent"].model_dump(mode="json") if outcome["alert_intent"] else None,
            "sns_dispatch": sns_res,
            "poll_errors": poll_errors,
        }

    @app.get("/scenarios")
    def list_scenarios() -> list[dict[str, Any]]:
        return [
            {
                "scenario_id": sc.scenario_id,
                "title": sc.title,
                "description": sc.description,
                "route": f"{sc.train1_number} ({sc.train1_boarding}→{sc.interchange_station}) + {sc.train2_number} ({sc.interchange_station}→{sc.destination})",
                "frames": [
                    {
                        "step": f.step,
                        "label": f.label,
                        "train1_delay_min": f.train1_delay_min,
                        "train1_age_min": f.train1_age_min,
                        "train1_unavailable": f.train1_unavailable,
                    }
                    for f in sc.frames
                ],
            }
            for sc in REPLAY_SCENARIOS.values()
        ]

    @app.post("/scenarios/{scenario_id}/run")
    def run_scenario_step(scenario_id: str, body: ScenarioRunRequest) -> dict[str, Any]:
        if scenario_id not in REPLAY_SCENARIOS:
            raise HTTPException(status_code=404, detail=f"Scenario {scenario_id} not found")

        sc = REPLAY_SCENARIOS[scenario_id]
        run_date = body.travel_date or datetime.now(tz=IST).date()

        journey: Optional[JourneyRecord] = None
        if body.journey_id:
            journey = db.get_journey(body.journey_id)

        if journey is None:
            # Create replay journey without live-polling over the replay frame
            tt1, orig1, _b, a1 = validate_leg(sc.train1_number, sc.train1_boarding, sc.interchange_station, run_date)
            tt2, orig2, b2, _d = validate_leg(sc.train2_number, sc.interchange_station, sc.destination, run_date)
            assert a1.arr_time and b2.dep_time
            now = datetime.now(tz=IST)
            journey = JourneyRecord(
                journey_id=f"J-{uuid.uuid4().hex[:8].upper()}",
                user_id="replay-demo",
                created_at=now,
                updated_at=now,
                train1_number=tt1.train_number,
                train1_name=tt1.train_name,
                train1_run_id=make_run_id(tt1.train_number, orig1),
                train1_boarding_station=sc.train1_boarding,
                interchange_station=sc.interchange_station,
                train1_scheduled_arrival=scheduled_datetime(orig1, a1.day_offset, a1.arr_time),
                train2_number=tt2.train_number,
                train2_name=tt2.train_name,
                train2_run_id=make_run_id(tt2.train_number, orig2),
                destination_station=sc.destination,
                train2_scheduled_departure=scheduled_datetime(orig2, b2.day_offset, b2.dep_time),
                transfer_buffer_min=sc.transfer_buffer_min,
                safety_margin_min=sc.safety_margin_min,
                contact_email="passenger@fogmode.demo",
                next_eval_at=now,
            )
            db.put_journey(journey)

        replay = ReplayProvider(scenario_id=scenario_id, step=body.step)
        t1_orig = date.fromisoformat(journey.train1_run_id.split("#", 1)[1])
        t2_orig = date.fromisoformat(journey.train2_run_id.split("#", 1)[1])
        t1_primary, t1_secondary, t2_update, eval_now = replay.build_updates(
            train1_origin_date=t1_orig,
            train2_origin_date=t2_orig,
            scheduled_t1_arrival=journey.train1_scheduled_arrival,
        )

        if t1_primary is not None:
            db.save_train_observation(
                update=t1_primary,
                next_poll_at=eval_now + timedelta(minutes=2),
                secondary=t1_secondary,
            )
        else:
            db.train_runs.delete_item(Key={"run_id": journey.train1_run_id})

        if t2_update is not None:
            db.save_train_observation(update=t2_update, next_poll_at=eval_now + timedelta(minutes=5))

        outcome = evaluate_and_persist_journey(journey_id=journey.journey_id, db=db, cfg=cfg, now=eval_now)
        try:
            sns_res = dispatch_pending_alerts(db=db, sns_client=get_sns_client(cfg), cfg=cfg)
        except Exception as exc:
            sns_res = {"sent": 0, "skipped": 0, "warning": str(exc)}

        return {
            "scenario_id": scenario_id,
            "frame": {
                "step": replay.current_frame().step,
                "label": replay.current_frame().label,
                "total_steps": len(sc.frames),
            },
            "journey": outcome["journey"].model_dump(mode="json"),
            "risk_result": outcome["result"].model_dump(mode="json"),
            "alert_created": outcome["alert_intent"].model_dump(mode="json") if outcome["alert_intent"] else None,
            "sns_dispatch": sns_res,
            "alerts": [a.model_dump(mode="json") for a in db.list_alerts(journey.journey_id)],
        }

    @app.post("/monitor/run")
    def trigger_monitor_cycle() -> dict[str, Any]:
        """Manually trigger the EventBridge-scheduled Monitoring Worker Lambda cycle."""
        return monitor_handler({}, None, store=db, sns_client=get_sns_client(cfg), settings=cfg)

    return app


app = create_app()
handler = Mangum(app)
