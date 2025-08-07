#!/usr/bin/env python3
import os
import aws_cdk as cdk
from stacks.api_stack import NaturalLanguageToSQLStack

app = cdk.App()

# Get configuration from context or environment variables
athena_database = app.node.try_get_context("athenaDatabase") or os.getenv(
    "ATHENA_DATABASE"
)
athena_output_location = app.node.try_get_context("athenaOutputLocation") or os.getenv(
    "ATHENA_OUTPUT_LOCATION"
)
bedrock_model_id = app.node.try_get_context("bedrockModelId") or os.getenv(
    "BEDROCK_MODEL_ID"
)
aws_region = (
    app.node.try_get_context("awsRegion") or os.getenv("AWS_REGION") or "us-west-2"
)
amazon_q_web_uri = app.node.try_get_context("amazonQWebUri") or os.getenv(
    "AMAZON_Q_WEB_URI"
)

# Validate required context values
if not athena_database:
    raise ValueError(
        "athenaDatabase context value is required. Use --context athenaDatabase=your-database"
    )
if not athena_output_location:
    raise ValueError(
        "athenaOutputLocation context value is required. Use --context athenaOutputLocation=s3://your-bucket/path"
    )
if not bedrock_model_id:
    raise ValueError(
        "bedrockModelId context value is required. Use --context bedrockModelId=your-model-id"
    )
if not amazon_q_web_uri:
    raise ValueError(
        "amazonQWebUri context value is required. Use --context amazonQWebUri=https://your-q-app.chat.qbusiness.region.on.aws"
    )

# Deploy the stack
stack = NaturalLanguageToSQLStack(
    app,
    "NaturalLanguageToSQLStack",
    description="Natural Language to SQL API with FastAPI, Lambda, and API Gateway",
    athena_database=athena_database,
    athena_output_location=athena_output_location,
    bedrock_model_id=bedrock_model_id,
    aws_region=aws_region,
    amazon_q_web_uri=amazon_q_web_uri,
)

app.synth()
