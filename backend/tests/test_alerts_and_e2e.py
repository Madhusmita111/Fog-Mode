"""End-to-end tests for Report 1 FastAPI, Monitor Lambda, DynamoDB Outbox, and SNS deduplication."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from fog_mode.api.app import create_app
from fog_mode.config import Settings
from fog_mode.contracts import (
    AlertIntent,
    ConnectionStatus,
    JourneyRecord,
    NormalizedTrainUpdate,
    RiskResult,
)
from fog_mode.lambdas.dispatcher import dispatcher_handler
from fog_mode.lambdas.monitor import monitor_handler
from fog_mode.providers.base import CompositeTrainProvider
from fog_mode.timetable import IST


class InMemoryTrainRunsTable:
    def __init__(self, store: "InMemoryDynamoStore") -> None:
        self.store = store

    def delete_item(self, Key: dict[str, Any]) -> None:
        self.store.train_runs_data.pop(Key["run_id"], None)


class InMemoryDynamoStore:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.train_runs_data: dict[str, tuple[NormalizedTrainUpdate, Optional[NormalizedTrainUpdate], datetime]] = {}
        self.train_runs = InMemoryTrainRunsTable(self)
        self.observations: dict[str, list[NormalizedTrainUpdate]] = {}
        self.journeys: dict[str, JourneyRecord] = {}
        self.outbox: dict[tuple[str, int], AlertIntent] = {}
        self.predictions: dict[str, list[RiskResult]] = {}

    def ensure_train_run(self, run_id: str, train_number: str, origin_date: str, next_poll_at: datetime) -> None:
        return None

    def save_train_observation(
        self,
        update: NormalizedTrainUpdate,
        next_poll_at: datetime,
        secondary: Optional[NormalizedTrainUpdate] = None,
    ) -> bool:
        self.observations.setdefault(update.run_id, []).append(update)
        existing = self.train_runs_data.get(update.run_id)
        if existing is not None and update.observed_at < existing[0].observed_at:
            return False
        self.train_runs_data[update.run_id] = (update, secondary, next_poll_at)
        return True

    def get_train_run(self, run_id: str) -> tuple[Optional[NormalizedTrainUpdate], Optional[NormalizedTrainUpdate]]:
        entry = self.train_runs_data.get(run_id)
        return (entry[0], entry[1]) if entry else (None, None)

    def get_recent_observations(self, run_id: str, limit: int = 10) -> list[NormalizedTrainUpdate]:
        return list(self.observations.get(run_id, []))[-limit:]

    def put_journey(self, journey: JourneyRecord) -> None:
        self.journeys[journey.journey_id] = journey

    def get_journey(self, journey_id: str) -> Optional[JourneyRecord]:
        return self.journeys.get(journey_id)

    def list_journeys(self, user_id: Optional[str] = None) -> list[JourneyRecord]:
        items = list(self.journeys.values())
        if user_id:
            items = [j for j in items if j.user_id == user_id]
        items.sort(key=lambda j: j.created_at, reverse=True)
        return items

    def list_active_journeys(self) -> list[JourneyRecord]:
        return [j for j in self.journeys.values() if j.active]

    def commit_risk_and_outbox(
        self,
        journey: JourneyRecord,
        result: RiskResult,
        alert_intent: Optional[AlertIntent],
        next_eval_minutes: int = 2,
    ) -> JourneyRecord:
        if alert_intent is not None:
            key = (alert_intent.journey_id, alert_intent.seq)
            if key in self.outbox:
                raise RuntimeError("TransactionCanceledException: Duplicate AlertOutbox item")
            self.outbox[key] = alert_intent

        updated = journey.model_copy(
            update={
                "updated_at": result.evaluated_at,
                "status": result.status,
                "data_quality": result.data_quality,
                "slack_minutes": result.slack_minutes,
                "incoming_eta": result.incoming_eta,
                "data_age_min": result.data_age_min,
                "provenance": result.provenance,
                "source": result.source,
                "reasons": result.reasons,
                "explanation": result.explanation,
                "alternatives": result.alternatives,
                "next_eval_at": result.evaluated_at + timedelta(minutes=next_eval_minutes),
                "last_alert_seq": alert_intent.seq if alert_intent else journey.last_alert_seq,
                "last_notified_status": result.status if alert_intent else journey.last_notified_status,
                "last_notified_slack": (
                    result.slack_minutes if alert_intent else journey.last_notified_slack
                ),
                "last_notified_at": alert_intent.created_at if alert_intent else journey.last_notified_at,
                "active": result.status != ConnectionStatus.MISSED,
            }
        )
        self.journeys[updated.journey_id] = updated
        self.predictions.setdefault(updated.journey_id, []).append(result)
        return updated

    def list_alerts(self, journey_id: str) -> list[AlertIntent]:
        items = [a for (jid, _), a in self.outbox.items() if jid == journey_id]
        items.sort(key=lambda a: a.seq, reverse=True)
        return items

    def list_pending_alerts(self) -> list[AlertIntent]:
        return [a for a in self.outbox.values() if a.delivery_status == "PENDING"]

    def mark_alert_delivered(self, journey_id: str, seq: int, status: str = "SENT") -> bool:
        alert = self.outbox.get((journey_id, seq))
        if alert is None or alert.delivery_status != "PENDING":
            return False
        self.outbox[(journey_id, seq)] = alert.model_copy(
            update={"delivery_status": status, "delivery_attempts": alert.delivery_attempts + 1}
        )
        return True

    def list_predictions(self, journey_id: str, limit: int = 20) -> list[RiskResult]:
        return list(reversed(self.predictions.get(journey_id, [])))[:limit]


class FakeSNS:
    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []

    def publish(self, TopicArn: str, Subject: str, Message: str, MessageAttributes: dict[str, Any]) -> dict[str, str]:
        self.published.append({"TopicArn": TopicArn, "Subject": Subject, "Message": Message})
        return {"MessageId": f"sns-{len(self.published)}"}


@pytest.fixture()
def test_env(monkeypatch):
    import sys

    settings = Settings(
        fog_mode_env="test",
        aws_region="ap-south-1",
        aws_endpoint_url=None,
        provider_mode="replay",
    )
    store = InMemoryDynamoStore(settings)
    sns = FakeSNS()
    api_mod = sys.modules["fog_mode.api.app"]
    monkeypatch.setattr(api_mod, "get_sns_client", lambda _cfg=None: sns)
    return settings, store, sns


def test_replay_scenarios_and_alert_deduplication(test_env) -> None:
    settings, store, sns = test_env
    client = TestClient(create_app(store=store, settings=settings))

    # 1. Creeping delay: Safe (0) -> Safe (1) -> Watch (2) -> At Risk (3) -> Same At Risk dedup (4) -> Likely Missed (5)
    r0 = client.post("/scenarios/creeping_delay/run", json={"step": 0, "travel_date": "2026-12-17"})
    assert r0.status_code == 200
    jid = r0.json()["journey"]["journey_id"]
    assert r0.json()["journey"]["status"] == "SAFE"
    assert len(sns.published) == 0

    r1 = client.post("/scenarios/creeping_delay/run", json={"step": 1, "journey_id": jid, "travel_date": "2026-12-17"})
    assert r1.json()["journey"]["status"] == "SAFE"

    r2 = client.post("/scenarios/creeping_delay/run", json={"step": 2, "journey_id": jid, "travel_date": "2026-12-17"})
    assert r2.json()["journey"]["status"] == "WATCH"
    assert len(sns.published) == 1

    r3 = client.post("/scenarios/creeping_delay/run", json={"step": 3, "journey_id": jid, "travel_date": "2026-12-17"})
    assert r3.json()["journey"]["status"] == "AT_RISK"
    assert r3.json()["journey"]["slack_minutes"] == 0.0
    assert len(sns.published) == 2

    # Same AT_RISK persists on step 4 -> must NOT resend duplicate SNS alert
    r4 = client.post("/scenarios/creeping_delay/run", json={"step": 4, "journey_id": jid, "travel_date": "2026-12-17"})
    assert r4.json()["journey"]["status"] == "AT_RISK"
    assert len(sns.published) == 2

    # Step 5 escalates to LIKELY_MISSED -> sends urgent alert + recommends backup 12156/11078
    r5 = client.post("/scenarios/creeping_delay/run", json={"step": 5, "journey_id": jid, "travel_date": "2026-12-17"})
    assert r5.json()["journey"]["status"] == "LIKELY_MISSED"
    assert len(sns.published) == 3
    assert len(r5.json()["journey"]["alternatives"]) >= 1

    # 2. Stale feed -> UNCERTAIN (never SAFE)
    rs = client.post("/scenarios/stale_feed/run", json={"step": 1, "travel_date": "2026-12-18"})
    assert rs.json()["journey"]["status"] == "UNCERTAIN"
    assert rs.json()["journey"]["data_quality"] == "STALE"

    # 3. Missed connection -> MISSED + next trains
    rm = client.post("/scenarios/missed_connection/run", json={"step": 1, "travel_date": "2026-12-19"})
    assert rm.json()["journey"]["status"] == "MISSED"
    assert len(rm.json()["journey"]["alternatives"]) >= 1


def test_eventbridge_monitor_lambda_polls_and_notifies(test_env) -> None:
    settings, store, sns = test_env
    client = TestClient(create_app(store=store, settings=settings))

    resp = client.post(
        "/journeys",
        json={
            "user_id": "worker-user",
            "train1_number": "12919",
            "train1_boarding_station": "INDB",
            "train1_boarding_date": "2026-12-17",
            "interchange_station": "BINA",
            "train2_number": "12138",
            "train2_boarding_date": "2026-12-17",
            "destination_station": "BPL",
            "transfer_buffer_min": 10,
            "safety_margin_min": 5,
            "contact_email": "test@example.com",
        },
    )
    assert resp.status_code == 201
    jid = resp.json()["journey_id"]

    class StubProvider:
        name = "railradar"

        def fetch_train_status(self, train_number, origin_date, interchange_station=None, authoritative_refresh=False):
            now = datetime.now(tz=IST)
            upd = NormalizedTrainUpdate(
                run_id=f"{train_number}#{origin_date.isoformat()}",
                train_number=train_number,
                origin_date=origin_date,
                observed_at=now - timedelta(minutes=1),
                fetched_at=now,
                source="railradar",
                last_station="VGLJ",
                delay_min=45,
            )
            return upd, {}

    comp = CompositeTrainProvider(primary=StubProvider())
    res = monitor_handler({}, None, store=store, provider=comp, sns_client=sns, settings=settings)
    assert res["active_journeys"] == 1
    assert res["evaluated"] == 1
    assert res["sns_dispatch"]["sent"] == 1

    # Re-running dispatcher does not double-send
    assert dispatcher_handler({}, None, store=store, sns_client=sns, settings=settings)["sent"] == 0
    assert len(client.get(f"/journeys/{jid}/history").json()["alerts"]) == 1
