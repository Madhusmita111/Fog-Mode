"""Bootstrap Fog Mode DynamoDB tables, SQS queues (+DLQs), and SNS topic on LocalStack."""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

# Allow running directly as `python infra/localstack/bootstrap.py`
BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import boto3

from fog_mode.config import Settings
from fog_mode.store.dynamo import DynamoStore, create_tables_if_missing


def wait_for_localstack(endpoint_url: str, timeout_s: int = 30) -> None:
    """Wait until LocalStack gateway responds on /_localstack/health."""
    health_url = f"{endpoint_url.rstrip('/')}/_localstack/health"
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(1.0)
    raise TimeoutError(f"LocalStack did not become ready at {health_url} within {timeout_s}s")


def bootstrap_localstack(endpoint_url: str = "http://localhost:4566", region: str = "ap-south-1") -> dict[str, str]:
    wait_for_localstack(endpoint_url)
    settings = Settings(
        fog_mode_env="local",
        aws_region=region,
        aws_access_key_id="test",
        aws_secret_access_key="test",
        aws_endpoint_url=endpoint_url,
    )
    boto_kwargs = {
        "region_name": region,
        "aws_access_key_id": "test",
        "aws_secret_access_key": "test",
        "endpoint_url": endpoint_url,
    }

    # 1. DynamoDB Tables + GSIs + Streams
    store = DynamoStore(settings)
    create_tables_if_missing(store)

    # 2. SQS Queues + DLQs
    sqs = boto3.client("sqs", **boto_kwargs)
    poll_dlq_url = sqs.create_queue(QueueName="fogmode-poll-dlq")["QueueUrl"]
    poll_dlq_arn = sqs.get_queue_attributes(QueueUrl=poll_dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    poll_q_url = sqs.create_queue(
        QueueName="fogmode-poll-queue",
        Attributes={
            "RedrivePolicy": json.dumps({"deadLetterTargetArn": poll_dlq_arn, "maxReceiveCount": "3"})
        },
    )["QueueUrl"]

    risk_dlq_url = sqs.create_queue(QueueName="fogmode-risk-dlq")["QueueUrl"]
    risk_dlq_arn = sqs.get_queue_attributes(QueueUrl=risk_dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    risk_q_url = sqs.create_queue(
        QueueName="fogmode-risk-queue",
        Attributes={
            "RedrivePolicy": json.dumps({"deadLetterTargetArn": risk_dlq_arn, "maxReceiveCount": "3"})
        },
    )["QueueUrl"]

    # 3. SNS Alert Topic + Audit Sink Queue for inspecting notifications locally
    sns = boto3.client("sns", **boto_kwargs)
    topic_arn = sns.create_topic(Name="fogmode-alerts")["TopicArn"]
    audit_q_url = sqs.create_queue(QueueName="fogmode-sns-audit-queue")["QueueUrl"]
    audit_q_arn = sqs.get_queue_attributes(QueueUrl=audit_q_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(TopicArn=topic_arn, Protocol="sqs", Endpoint=audit_q_arn)

    # 4. S3 Bucket for raw payloads / replay artifacts
    s3 = boto3.client("s3", **boto_kwargs)
    try:
        s3.create_bucket(
            Bucket="fogmode-replay-artifacts",
            CreateBucketConfiguration={"LocationConstraint": region},
        )
    except Exception:
        pass

    result = {
        "endpoint_url": endpoint_url,
        "poll_queue_url": poll_q_url,
        "risk_queue_url": risk_q_url,
        "sns_topic_arn": topic_arn,
        "sns_audit_queue_url": audit_q_url,
    }
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    bootstrap_localstack()
