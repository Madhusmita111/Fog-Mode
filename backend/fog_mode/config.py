"""Configuration settings loaded from environment variables."""

from functools import lru_cache
from typing import Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for Fog Mode API, workers, and AWS/LocalStack clients."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    fog_mode_env: str = "local"
    aws_region: str = "ap-south-1"
    aws_access_key_id: str = "test"
    aws_secret_access_key: str = "test"
    aws_endpoint_url: Optional[str] = "http://localhost:4566"

    @field_validator("aws_endpoint_url", mode="before")
    @classmethod
    def blank_endpoint_to_none(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    # DynamoDB tables
    ddb_train_runs_table: str = "fogmode-train-runs"
    ddb_observations_table: str = "fogmode-observations"
    ddb_journeys_table: str = "fogmode-journeys"
    ddb_alert_outbox_table: str = "fogmode-alert-outbox"
    ddb_prediction_log_table: str = "fogmode-prediction-log"

    # SQS & SNS
    sqs_poll_queue_url: str = "http://localhost:4566/000000000000/fogmode-poll-queue"
    sqs_risk_queue_url: str = "http://localhost:4566/000000000000/fogmode-risk-queue"
    sns_alert_topic_arn: str = "arn:aws:sns:ap-south-1:000000000000:fogmode-alerts"

    # External railway APIs
    railradar_api_key: str = ""
    railradar_base_url: str = "https://api.railradar.in/v1"
    railcore_api_key: str = ""
    railcore_base_url: str = "https://ir.railcore.tech/v1"
    provider_mode: str = "replay"  # replay | live | hybrid

    # Risk engine & alert policy
    model_version: str = "0.2.0"
    monte_carlo_samples: int = 1500
    monte_carlo_seed: int = 42
    default_gate_buffer_min: int = 5
    default_safety_margin_min: int = 5
    alert_cooldown_minutes: int = 15


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
