"""AlertOutbox Dispatcher Lambda publishing deduplicated notifications to Amazon SNS."""

from __future__ import annotations

import json
from typing import Any, Optional

from fog_mode.config import Settings, get_settings
from fog_mode.lambdas.aws_clients import get_sns_client
from fog_mode.store.dynamo import DynamoStore


def _extract_attr(img: dict[str, Any], key: str) -> Any:
    val = img.get(key)
    if isinstance(val, dict):
        if "S" in val:
            return val["S"]
        if "N" in val:
            return int(val["N"])
    return val


def dispatch_pending_alerts(
    db: DynamoStore,
    sns_client: Any,
    cfg: Settings,
) -> dict[str, Any]:
    """Dispatch all PENDING AlertOutbox items idempotently via Amazon SNS."""
    pending = db.list_pending_alerts()
    sent = 0
    skipped = 0

    for alert in pending:
        claimed = db.mark_alert_delivered(alert.journey_id, alert.seq, status="SENT")
        if not claimed:
            skipped += 1
            continue

        subject = str(alert.payload.get("subject") or f"Fog Mode Alert: {alert.type.value}")[:100]
        message = str(alert.payload.get("message") or json.dumps(alert.payload))
        sns_client.publish(
            TopicArn=cfg.sns_alert_topic_arn,
            Subject=subject,
            Message=message,
            MessageAttributes={
                "journey_id": {"DataType": "String", "StringValue": alert.journey_id},
                "alert_type": {"DataType": "String", "StringValue": alert.type.value},
                "dedupe_key": {"DataType": "String", "StringValue": alert.dedupe_key},
            },
        )
        sent += 1

    return {"sent": sent, "skipped": skipped}


def dispatcher_handler(
    event: dict[str, Any],
    context: Any = None,
    store: Optional[DynamoStore] = None,
    sns_client: Any = None,
    settings: Optional[Settings] = None,
) -> dict[str, Any]:
    """Handle AlertOutbox DynamoDB Stream events or scheduled dispatch."""
    cfg = settings or get_settings()
    db = store or DynamoStore(cfg)
    sns = sns_client or get_sns_client(cfg)

    records = event.get("Records", [])
    if not records:
        return dispatch_pending_alerts(db=db, sns_client=sns, cfg=cfg)

    sent = 0
    skipped = 0
    for rec in records:
        if rec.get("eventName") != "INSERT":
            continue
        new_img = rec.get("dynamodb", {}).get("NewImage", {})
        journey_id = _extract_attr(new_img, "journey_id")
        seq = int(_extract_attr(new_img, "seq"))
        delivery_status = _extract_attr(new_img, "delivery_status")
        if delivery_status != "PENDING":
            skipped += 1
            continue

        claimed = db.mark_alert_delivered(journey_id, seq, status="SENT")
        if not claimed:
            skipped += 1
            continue

        # Load full outbox record to get subject/message cleanly
        alerts = db.list_alerts(journey_id)
        match = next((a for a in alerts if a.seq == seq), None)
        if match is None:
            skipped += 1
            continue

        subject = str(match.payload.get("subject") or f"Fog Mode Alert: {match.type.value}")[:100]
        message = str(match.payload.get("message") or json.dumps(match.payload))
        sns.publish(
            TopicArn=cfg.sns_alert_topic_arn,
            Subject=subject,
            Message=message,
            MessageAttributes={
                "journey_id": {"DataType": "String", "StringValue": journey_id},
                "alert_type": {"DataType": "String", "StringValue": match.type.value},
                "dedupe_key": {"DataType": "String", "StringValue": match.dedupe_key},
            },
        )
        sent += 1

    return {"sent": sent, "skipped": skipped}
