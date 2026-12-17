#!/usr/bin/env python3
"""AWS CDK entry point for deploying Fog Mode to AWS."""

import os

import aws_cdk as cdk

from fog_mode_stack import FogModeStack

app = cdk.App()
FogModeStack(
    app,
    "FogModeStack",
    env=cdk.Environment(
        account=os.getenv("CDK_DEFAULT_ACCOUNT"),
        region=os.getenv("CDK_DEFAULT_REGION", "ap-south-1"),
    ),
)
app.synth()
