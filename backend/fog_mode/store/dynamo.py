"""DynamoDB persistence layer with conditional updates and atomic TransactWriteItems."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Optional

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from pydantic import ValidationError

from fog_mode.config import Settings, get_settings
from fog_mode.contracts import (
    AlertIntent,
    ConnectionStatus,
    JourneyRecord,
    NormalizedTrainUpdate,
    RiskResult,
)


def _to_ddb(obj: Any) -> Any:
    """Recursively convert floats to Decimal for DynamoDB compatibility."""
    if isinstance(obj, float):
        return Decimal(str(obj))
    if isinstance(obj, dict):
        return {k: _to_ddb(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_to_ddb(v) for v in obj]
    return obj


def _from_ddb(obj: Any) -> Any:
    """Recursively convert Decimal back to int/float."""
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: _from_ddb(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_from_ddb(v) for v in obj]
    return obj


class DynamoStore:
    """Access-pattern-driven DynamoDB repository for Fog Mode."""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        kwargs: dict[str, Any] = {
            "region_name": self.settings.aws_region,
            "aws_access_key_id": self.settings.aws_access_key_id,
            "aws_secret_access_key": self.settings.aws_secret_access_key,
        }
        if self.settings.aws_endpoint_url:
            kwargs["endpoint_url"] = self.settings.aws_endpoint_url

        self.resource = boto3.resource("dynamodb", **kwargs)
        self.client = boto3.client("dynamodb", **kwargs)
        self.train_runs = self.resource.Table(self.settings.ddb_train_runs_table)
        self.observations = self.resource.Table(self.settings.ddb_observations_table)
        self.journeys = self.resource.Table(self.settings.ddb_journeys_table)
        self.alert_outbox = self.resource.Table(self.settings.ddb_alert_outbox_table)
        self.prediction_log = self.resource.Table(self.settings.ddb_prediction_log_table)

    def ensure_train_run(
        self,
        run_id: str,
        train_number: str,
        origin_date: str,
        next_poll_at: datetime,
    ) -> None:
        """Create a TrainRun stub if one does not already exist."""
        try:
            self.train_runs.put_item(
                Item=_to_ddb(
                    {
                        "run_id": run_id,
                        "train_number": train_number,
                        "origin_date": origin_date,
                        "next_poll_at": next_poll_at.isoformat(),
                        "version": 0,
                        "active": True,
                    }
                ),
                ConditionExpression="attribute_not_exists(run_id)",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def save_train_observation(
        self,
        update: NormalizedTrainUpdate,
        next_poll_at: datetime,
        secondary: Optional[NormalizedTrainUpdate] = None,
    ) -> bool:
        """Write append-only Observation and conditionally update TrainRun if observation is newer."""
        obs_item = update.model_dump(mode="json")
        obs_item["sk"] = f"{update.observed_at.isoformat()}#{update.source}"
        self.observations.put_item(Item=_to_ddb(obs_item))

        if secondary is not None:
            sec_item = secondary.model_dump(mode="json")
            sec_item["sk"] = f"{secondary.observed_at.isoformat()}#{secondary.source}"
            self.observations.put_item(Item=_to_ddb(sec_item))

        run_payload = update.model_dump(mode="json")
        run_payload["next_poll_at"] = next_poll_at.isoformat()
        run_payload["active"] = update.status.value not in ("ARRIVED", "CANCELLED")
        if secondary is not None:
            run_payload["secondary_snapshot"] = secondary.model_dump(mode="json")

        try:
            self.train_runs.put_item(
                Item=_to_ddb(run_payload),
                ConditionExpression="attribute_not_exists(observed_at) OR observed_at <= :obs",
                ExpressionAttributeValues={":obs": update.observed_at.isoformat()},
            )
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def get_train_run(self, run_id: str) -> tuple[Optional[NormalizedTrainUpdate], Optional[NormalizedTrainUpdate]]:
        """Return latest primary and optional secondary TrainRun snapshots."""
        resp = self.train_runs.get_item(Key={"run_id": run_id})
        item = resp.get("Item")
        if not item or "observed_at" not in item:
            return None, None
        clean = _from_ddb(item)
        sec_raw = clean.pop("secondary_snapshot", None)
        primary = NormalizedTrainUpdate.model_validate(clean)
        secondary = NormalizedTrainUpdate.model_validate(sec_raw) if sec_raw else None
        return primary, secondary

    def get_recent_observations(self, run_id: str, limit: int = 10) -> list[NormalizedTrainUpdate]:
        """Return the last N observations for ETA drift and sudden-jump checks."""
        resp = self.observations.query(
            KeyConditionExpression=Key("run_id").eq(run_id),
            ScanIndexForward=False,
            Limit=limit,
        )
        items = [_from_ddb(i) for i in resp.get("Items", [])]
        items.reverse()
        return [NormalizedTrainUpdate.model_validate(i) for i in items]

    def put_journey(self, journey: JourneyRecord) -> None:
        """Persist a Journey item with GSIs."""
        item = journey.model_dump(mode="json")
        item["pk"] = f"USER#{journey.user_id}"
        item["sk"] = f"J#{journey.journey_id}"
        self.journeys.put_item(Item=_to_ddb(item))

    def get_journey(self, journey_id: str) -> Optional[JourneyRecord]:
        """Fetch a journey by journey_id using GSI_ByJourneyId."""
        resp = self.journeys.query(
            IndexName="GSI_ByJourneyId",
            KeyConditionExpression=Key("journey_id").eq(journey_id),
            Limit=1,
        )
        items = resp.get("Items", [])
        if not items:
            return None
        return JourneyRecord.model_validate(_from_ddb(items[0]))

    def list_journeys(self, user_id: Optional[str] = None) -> list[JourneyRecord]:
        """List journeys for a user or across all users."""
        if user_id:
            resp = self.journeys.query(KeyConditionExpression=Key("pk").eq(f"USER#{user_id}"))
            items = resp.get("Items", [])
        else:
            resp = self.journeys.scan()
            items = resp.get("Items", [])
        records: list[JourneyRecord] = []
        for raw in items:
            try:
                records.append(JourneyRecord.model_validate(_from_ddb(raw)))
            except ValidationError:
                continue
        records.sort(key=lambda j: j.created_at, reverse=True)
        return records

    def list_active_journeys(self) -> list[JourneyRecord]:
        """List active journeys requiring scheduled monitoring."""
        return [j for j in self.list_journeys() if j.active]

    def commit_risk_and_outbox(
        self,
        journey: JourneyRecord,
        result: RiskResult,
        alert_intent: Optional[AlertIntent],
        next_eval_minutes: int = 2,
    ) -> JourneyRecord:
        """Atomically update Journey state and write AlertOutbox using TransactWriteItems."""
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

        journey_item = updated.model_dump(mode="json")
        journey_item["pk"] = f"USER#{updated.user_id}"
        journey_item["sk"] = f"J#{updated.journey_id}"

        serializer = boto3.dynamodb.types.TypeSerializer()
        ddb_journey = {k: serializer.serialize(v) for k, v in _to_ddb(journey_item).items()}

        transact_items: list[dict[str, Any]] = [
            {
                "Put": {
                    "TableName": self.settings.ddb_journeys_table,
                    "Item": ddb_journey,
                }
            }
        ]

        if alert_intent is not None:
            outbox_item = alert_intent.model_dump(mode="json")
            outbox_item["sk"] = f"SEQ#{alert_intent.seq:06d}"
            ddb_outbox = {k: serializer.serialize(v) for k, v in _to_ddb(outbox_item).items()}
            transact_items.append(
                {
                    "Put": {
                        "TableName": self.settings.ddb_alert_outbox_table,
                        "Item": ddb_outbox,
                        "ConditionExpression": "attribute_not_exists(journey_id) AND attribute_not_exists(sk)",
                    }
                }
            )

        self.client.transact_write_items(TransactItems=transact_items)

        pred_item = result.model_dump(mode="json")
        pred_item["sk"] = result.evaluated_at.isoformat()
        self.prediction_log.put_item(Item=_to_ddb(pred_item))

        return updated

    def list_alerts(self, journey_id: str) -> list[AlertIntent]:
        """Retrieve alert history for a journey."""
        resp = self.alert_outbox.query(
            KeyConditionExpression=Key("journey_id").eq(journey_id),
            ScanIndexForward=False,
        )
        return [AlertIntent.model_validate(_from_ddb(i)) for i in resp.get("Items", [])]

    def list_pending_alerts(self) -> list[AlertIntent]:
        """Query AlertOutbox for pending alerts."""
        resp = self.alert_outbox.query(
            IndexName="GSI_PendingAlerts",
            KeyConditionExpression=Key("delivery_status").eq("PENDING"),
        )
        return [AlertIntent.model_validate(_from_ddb(i)) for i in resp.get("Items", [])]

    def mark_alert_delivered(self, journey_id: str, seq: int, status: str = "SENT") -> bool:
        """Idempotently claim & mark an AlertOutbox record as SENT."""
        sk = f"SEQ#{seq:06d}"
        try:
            self.alert_outbox.update_item(
                Key={"journey_id": journey_id, "sk": sk},
                UpdateExpression="SET delivery_status = :s, delivery_attempts = delivery_attempts + :inc",
                ConditionExpression="delivery_status = :pending",
                ExpressionAttributeValues={
                    ":s": status,
                    ":inc": 1,
                    ":pending": "PENDING",
                },
            )
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def list_predictions(self, journey_id: str, limit: int = 20) -> list[RiskResult]:
        """Retrieve recent risk evaluation snapshots for a journey."""
        resp = self.prediction_log.query(
            KeyConditionExpression=Key("journey_id").eq(journey_id),
            ScanIndexForward=False,
            Limit=limit,
        )
        return [RiskResult.model_validate(_from_ddb(i)) for i in resp.get("Items", [])]


def create_tables_if_missing(store: DynamoStore) -> None:
    """Provision DynamoDB tables + GSIs (used by LocalStack bootstrap)."""
    client = store.client
    existing = set(client.list_tables()["TableNames"])
    s = store.settings

    if s.ddb_train_runs_table not in existing:
        client.create_table(
            TableName=s.ddb_train_runs_table,
            AttributeDefinitions=[{"AttributeName": "run_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "run_id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )

    if s.ddb_observations_table not in existing:
        client.create_table(
            TableName=s.ddb_observations_table,
            AttributeDefinitions=[
                {"AttributeName": "run_id", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "run_id", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )

    if s.ddb_journeys_table not in existing:
        client.create_table(
            TableName=s.ddb_journeys_table,
            AttributeDefinitions=[
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
                {"AttributeName": "journey_id", "AttributeType": "S"},
                {"AttributeName": "train1_run_id", "AttributeType": "S"},
                {"AttributeName": "train2_run_id", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "pk", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI_ByJourneyId",
                    "KeySchema": [{"AttributeName": "journey_id", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "GSI_ByTrain1Run",
                    "KeySchema": [
                        {"AttributeName": "train1_run_id", "KeyType": "HASH"},
                        {"AttributeName": "journey_id", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "GSI_ByTrain2Run",
                    "KeySchema": [
                        {"AttributeName": "train2_run_id", "KeyType": "HASH"},
                        {"AttributeName": "journey_id", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
            BillingMode="PAY_PER_REQUEST",
        )

    if s.ddb_alert_outbox_table not in existing:
        client.create_table(
            TableName=s.ddb_alert_outbox_table,
            AttributeDefinitions=[
                {"AttributeName": "journey_id", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
                {"AttributeName": "delivery_status", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "journey_id", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI_PendingAlerts",
                    "KeySchema": [
                        {"AttributeName": "delivery_status", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )

    if s.ddb_prediction_log_table not in existing:
        client.create_table(
            TableName=s.ddb_prediction_log_table,
            AttributeDefinitions=[
                {"AttributeName": "journey_id", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "journey_id", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
