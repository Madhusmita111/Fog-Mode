"""Verify end-to-end Fog Mode flow against a running LocalStack instance."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import boto3
from fastapi.testclient import TestClient

from fog_mode.api.app import create_app
from fog_mode.config import Settings
from fog_mode.store.dynamo import DynamoStore
from infra.localstack.bootstrap import bootstrap_localstack


def verify_localstack() -> None:
    info = bootstrap_localstack()
    settings = Settings(
        fog_mode_env="local",
        aws_region="ap-south-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
        aws_endpoint_url=info["endpoint_url"],
        sqs_poll_queue_url=info["poll_queue_url"],
        sqs_risk_queue_url=info["risk_queue_url"],
        sns_alert_topic_arn=info["sns_topic_arn"],
    )
    store = DynamoStore(settings)
    client = TestClient(create_app(store=store, settings=settings))

    # Step through creeping_delay scenario against real LocalStack DynamoDB + SNS (fresh date)
    r0 = client.post("/scenarios/creeping_delay/run", json={"step": 0, "travel_date": "2026-12-20"})
    r0.raise_for_status()
    jid = r0.json()["journey"]["journey_id"]

    r1 = client.post("/scenarios/creeping_delay/run", json={"step": 1, "journey_id": jid, "travel_date": "2026-12-20"})
    r1.raise_for_status()
    r2 = client.post("/scenarios/creeping_delay/run", json={"step": 2, "journey_id": jid, "travel_date": "2026-12-20"})
    r2.raise_for_status()
    r3 = client.post("/scenarios/creeping_delay/run", json={"step": 3, "journey_id": jid, "travel_date": "2026-12-20"})
    r3.raise_for_status()
    payload = r3.json()
    print(f"Journey {jid} -> status={payload['journey']['status']} slack={payload['journey']['slack_minutes']}m")

    sqs = boto3.client(
        "sqs",
        region_name="ap-south-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
        endpoint_url=info["endpoint_url"],
    )
    msgs = sqs.receive_message(QueueUrl=info["sns_audit_queue_url"], MaxNumberOfMessages=10).get("Messages", [])
    print(f"LocalStack SNS notifications received on audit queue: {len(msgs)}")
    for m in msgs:
        body = json.loads(m["Body"])
        print(" - SNS Subject:", body.get("Subject"))


if __name__ == "__main__":
    verify_localstack()
