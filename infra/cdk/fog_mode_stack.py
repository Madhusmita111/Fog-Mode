"""AWS CDK v2 stack for Fog Mode (Report 1 Architecture: FastAPI + EventBridge + Lambda + DynamoDB + SNS)."""

from __future__ import annotations

from pathlib import Path

import aws_cdk as cdk
from aws_cdk import (
    Duration,
    RemovalPolicy,
    aws_apigateway as apigw,
    aws_dynamodb as ddb,
    aws_events as events,
    aws_events_targets as targets,
    aws_lambda as _lambda,
    aws_sns as sns,
)
from constructs import Construct


class FogModeStack(cdk.Stack):
    """Provisions DynamoDB, EventBridge, Monitoring Lambda, FastAPI Lambda + API Gateway, and SNS."""

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        backend_path = str(Path(__file__).resolve().parents[2] / "backend")

        # 1. DynamoDB Tables
        train_runs_table = ddb.Table(
            self,
            "TrainRunsTable",
            partition_key=ddb.Attribute(name="run_id", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )

        observations_table = ddb.Table(
            self,
            "ObservationsTable",
            partition_key=ddb.Attribute(name="run_id", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="sk", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )

        journeys_table = ddb.Table(
            self,
            "JourneysTable",
            partition_key=ddb.Attribute(name="pk", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="sk", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )
        journeys_table.add_global_secondary_index(
            index_name="GSI_ByJourneyId",
            partition_key=ddb.Attribute(name="journey_id", type=ddb.AttributeType.STRING),
        )
        journeys_table.add_global_secondary_index(
            index_name="GSI_ByTrain1Run",
            partition_key=ddb.Attribute(name="train1_run_id", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="journey_id", type=ddb.AttributeType.STRING),
        )
        journeys_table.add_global_secondary_index(
            index_name="GSI_ByTrain2Run",
            partition_key=ddb.Attribute(name="train2_run_id", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="journey_id", type=ddb.AttributeType.STRING),
        )

        alert_outbox_table = ddb.Table(
            self,
            "AlertOutboxTable",
            partition_key=ddb.Attribute(name="journey_id", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="sk", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )
        alert_outbox_table.add_global_secondary_index(
            index_name="GSI_PendingAlerts",
            partition_key=ddb.Attribute(name="delivery_status", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="created_at", type=ddb.AttributeType.STRING),
        )

        prediction_log_table = ddb.Table(
            self,
            "PredictionLogTable",
            partition_key=ddb.Attribute(name="journey_id", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="sk", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # 2. SNS Alert Topic
        alerts_topic = sns.Topic(self, "FogModeAlertsTopic", display_name="Fog Mode Connection Alerts")

        common_env = {
            "FOG_MODE_ENV": "aws",
            "AWS_ENDPOINT_URL": "",
            "DDB_TRAIN_RUNS_TABLE": train_runs_table.table_name,
            "DDB_OBSERVATIONS_TABLE": observations_table.table_name,
            "DDB_JOURNEYS_TABLE": journeys_table.table_name,
            "DDB_ALERT_OUTBOX_TABLE": alert_outbox_table.table_name,
            "DDB_PREDICTION_LOG_TABLE": prediction_log_table.table_name,
            "SNS_ALERT_TOPIC_ARN": alerts_topic.topic_arn,
            "PROVIDER_MODE": "hybrid",
        }

        lambda_code = _lambda.Code.from_asset(
            backend_path,
            bundling=cdk.BundlingOptions(
                image=_lambda.Runtime.PYTHON_3_10.bundling_image,
                command=[
                    "bash",
                    "-c",
                    "pip install -r requirements.txt -t /asset-output && cp -r fog_mode /asset-output/",
                ],
            ),
        )

        # 3. FastAPI Application API + Scheduled Monitoring Worker Lambda
        api_fn = _lambda.Function(
            self,
            "FastApiAppLambda",
            runtime=_lambda.Runtime.PYTHON_3_10,
            handler="fog_mode.api.app.handler",
            code=lambda_code,
            environment=common_env,
            timeout=Duration.seconds(30),
            memory_size=512,
        )

        monitor_fn = _lambda.Function(
            self,
            "MonitoringWorkerLambda",
            runtime=_lambda.Runtime.PYTHON_3_10,
            handler="fog_mode.lambdas.monitor.monitor_handler",
            code=lambda_code,
            environment=common_env,
            timeout=Duration.seconds(60),
            memory_size=512,
        )

        for fn in (api_fn, monitor_fn):
            train_runs_table.grant_read_write_data(fn)
            observations_table.grant_read_write_data(fn)
            journeys_table.grant_read_write_data(fn)
            alert_outbox_table.grant_read_write_data(fn)
            prediction_log_table.grant_read_write_data(fn)
            alerts_topic.grant_publish(fn)

        # 4. EventBridge Scheduled Checks (every 2 minutes)
        events.Rule(
            self,
            "MonitoringScheduleRule",
            schedule=events.Schedule.rate(Duration.minutes(2)),
            targets=[targets.LambdaFunction(monitor_fn)],
        )

        # 5. API Gateway exposing FastAPI
        api = apigw.LambdaRestApi(
            self,
            "FogModeApi",
            handler=api_fn,
            proxy=True,
            default_cors_preflight_options=apigw.CorsOptions(
                allow_origins=apigw.Cors.ALL_ORIGINS,
                allow_methods=apigw.Cors.ALL_METHODS,
            ),
        )

        cdk.CfnOutput(self, "ApiUrl", value=api.url)
        cdk.CfnOutput(self, "AlertsTopicArn", value=alerts_topic.topic_arn)
