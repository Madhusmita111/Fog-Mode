"""AWS SQS and SNS client factories supporting both LocalStack and real AWS."""

from __future__ import annotations

from typing import Any, Optional

import boto3

from fog_mode.config import Settings, get_settings


def _boto_kwargs(settings: Settings) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "region_name": settings.aws_region,
        "aws_access_key_id": settings.aws_access_key_id,
        "aws_secret_access_key": settings.aws_secret_access_key,
    }
    if settings.aws_endpoint_url:
        kwargs["endpoint_url"] = settings.aws_endpoint_url
    return kwargs


def get_sqs_client(settings: Optional[Settings] = None):
    s = settings or get_settings()
    return boto3.client("sqs", **_boto_kwargs(s))


def get_sns_client(settings: Optional[Settings] = None):
    s = settings or get_settings()
    return boto3.client("sns", **_boto_kwargs(s))
