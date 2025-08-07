from aws_cdk import (
    Stack,
    Duration,
    CfnOutput,
    RemovalPolicy,
    aws_lambda as _lambda,
    aws_apigateway as apigateway,
    aws_iam as iam,
    aws_glue as glue,
    aws_secretsmanager as secretsmanager,
    aws_dynamodb as dynamodb,
    Fn,
    CustomResource,
    custom_resources as cr,
)
from constructs import Construct
import boto3
import json
import secrets
import uuid
from datetime import datetime


class NaturalLanguageToSQLStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        athena_database: str,
        athena_output_location: str,
        bedrock_model_id: str,
        aws_region: str,
        amazon_q_web_uri: str,
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # Validate required parameters
        if not athena_database:
            raise ValueError("athena_database is required")
        if not athena_output_location:
            raise ValueError("athena_output_location is required")
        if not bedrock_model_id:
            raise ValueError("bedrock_model_id is required")
        if not amazon_q_web_uri:
            raise ValueError("amazon_q_web_uri is required")

        # Extract S3 bucket name from Athena output location
        # Format can be either "s3://bucket-name" or "s3://bucket-name/path"
        # Remove trailing slash if present
        athena_output_location = athena_output_location.rstrip("/")
        athena_bucket_parts = athena_output_location.replace("s3://", "").split("/")
        athena_bucket_name = athena_bucket_parts[0]

        # Create IAM role for Lambda
        lambda_role = iam.Role(
            self,
            "NLToSQLLambdaRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name(
                    "service-role/AWSLambdaBasicExecutionRole"
                )
            ],
        )

        # Add permissions for Bedrock
        lambda_role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=[
                    "bedrock:InvokeModel",
                    "bedrock:InvokeModelWithResponseStream",
                ],
                resources=["*"],  # Bedrock model ARNs vary by region, so we use * here
            )
        )

        # Add permissions for Athena with specific resources
        lambda_role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=[
                    "athena:StartQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetQueryResults",
                    "athena:StopQueryExecution",
                    "athena:GetWorkGroup",
                ],
                resources=[
                    f"arn:aws:athena:{aws_region}:{self.account}:workgroup/primary",
                    f"arn:aws:athena:{aws_region}:{self.account}:database/{athena_database}",
                ],
            )
        )

        # Add permissions for Glue with specific resources
        lambda_role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=[
                    "glue:GetDatabase",
                    "glue:GetDatabases",
                    "glue:GetTable",
                    "glue:GetTables",
                    "glue:GetPartition",
                    "glue:GetPartitions",
                ],
                resources=[
                    f"arn:aws:glue:{aws_region}:{self.account}:catalog",
                    f"arn:aws:glue:{aws_region}:{self.account}:database/{athena_database}",
                    f"arn:aws:glue:{aws_region}:{self.account}:table/{athena_database}/*",
                ],
            )
        )

        # Add permissions for S3 (Athena query results)
        lambda_role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=[
                    "s3:GetObject",
                    "s3:PutObject",
                    "s3:DeleteObject",
                    "s3:ListBucket",
                    "s3:GetBucketLocation",
                    "s3:CreateBucket",
                ],
                resources=[
                    f"arn:aws:s3:::{athena_bucket_name}",
                    f"arn:aws:s3:::{athena_bucket_name}/*",
                ],
            )
        )

        # Create custom resource to manage OAuth credentials
        # This ensures credentials persist across stack updates
        oauth_creds_provider = cr.Provider(
            self,
            "OAuthCredsProvider",
            on_event_handler=_lambda.Function(
                self,
                "OAuthCredsHandler",
                runtime=_lambda.Runtime.PYTHON_3_11,
                handler="index.handler",
                code=_lambda.Code.from_inline(
                    """
import boto3
import json
import secrets
import uuid
from datetime import datetime

def handler(event, context):
    print(f"Event: {json.dumps(event)}")
    
    request_type = event['RequestType']
    props = event['ResourceProperties']
    secret_name = props['SecretName']
    amazon_q_web_uri = props.get('AmazonQWebUri', '')
    
    secrets_client = boto3.client('secretsmanager')
    
    if request_type == 'Create' or request_type == 'Update':
        try:
            # Try to get existing secret
            try:
                response = secrets_client.get_secret_value(SecretId=secret_name)
                existing_secret = json.loads(response['SecretString'])
                print(f"Found existing OAuth credentials for {secret_name}")
                
                return {
                    'PhysicalResourceId': secret_name,
                    'Data': {
                        'ClientId': existing_secret['client_id'],
                        'SecretArn': response['ARN']
                    }
                }
            except secrets_client.exceptions.ResourceNotFoundException:
                print(f"No existing secret found, creating new OAuth credentials for {secret_name}")
                
                # Generate new credentials only if secret doesn't exist
                client_id = str(uuid.uuid4())
                client_secret = secrets.token_urlsafe(32)
                jwt_secret = secrets.token_urlsafe(64)
                created_at = datetime.now().isoformat()
                
                # Build redirect URI from Amazon Q Web URI
                redirect_uri = amazon_q_web_uri
                if redirect_uri:
                    if redirect_uri.endswith('/'):
                        redirect_uri += 'oauth/callback'
                    else:
                        redirect_uri += '/oauth/callback'
                else:
                    redirect_uri = 'https://your-q-app.chat.qbusiness.region.on.aws/oauth/callback'
                
                secret_value = {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "jwt_secret": jwt_secret,
                    "redirect_uri": redirect_uri,
                    "created_at": created_at,
                    "description": "OAuth client credentials for API authentication"
                }
                
                # Create the secret
                response = secrets_client.create_secret(
                    Name=secret_name,
                    Description="OAuth client credentials for Natural Language to SQL API",
                    SecretString=json.dumps(secret_value)
                )
                
                print(f"Created new OAuth credentials with client_id: {client_id}")
                
                return {
                    'PhysicalResourceId': secret_name,
                    'Data': {
                        'ClientId': client_id,
                        'SecretArn': response['ARN']
                    }
                }
                
        except Exception as e:
            print(f"Error managing OAuth credentials: {str(e)}")
            raise
            
    elif request_type == 'Delete':
        # Don't delete the secret on stack deletion to preserve credentials
        print(f"Stack deletion - preserving OAuth credentials in {secret_name}")
        return {
            'PhysicalResourceId': secret_name
        }
    
    return {
        'PhysicalResourceId': secret_name
    }
"""
                ),
                timeout=Duration.minutes(2),
                initial_policy=[
                    iam.PolicyStatement(
                        effect=iam.Effect.ALLOW,
                        actions=[
                            "secretsmanager:CreateSecret",
                            "secretsmanager:GetSecretValue",
                            "secretsmanager:DescribeSecret",
                            "secretsmanager:UpdateSecret",
                            "secretsmanager:PutSecretValue",
                        ],
                        resources=["*"],
                    ),
                    iam.PolicyStatement(
                        effect=iam.Effect.ALLOW,
                        actions=[
                            "logs:CreateLogGroup",
                            "logs:CreateLogStream",
                            "logs:PutLogEvents",
                        ],
                        resources=["*"],
                    ),
                ],
            ),
        )

        # Create custom resource for OAuth credentials
        oauth_creds_resource = CustomResource(
            self,
            "OAuthCredentials",
            service_token=oauth_creds_provider.service_token,
            properties={
                "SecretName": f"{self.stack_name}-oauth-creds",
                "AmazonQWebUri": amazon_q_web_uri,
            },
        )

        # Get the outputs from the custom resource
        client_id = oauth_creds_resource.get_att_string("ClientId")
        oauth_secret_arn = oauth_creds_resource.get_att_string("SecretArn")

        # Create a reference to the existing secret for other resources
        oauth_secret = secretsmanager.Secret.from_secret_complete_arn(
            self, "OAuthSecret", secret_complete_arn=oauth_secret_arn
        )

        # Create DynamoDB table for OAuth authorization codes
        oauth_table = dynamodb.Table(
            self,
            "OAuthAuthorizationCodes",
            table_name="oauth-authorization-codes",
            partition_key=dynamodb.Attribute(
                name="authorization_code", type=dynamodb.AttributeType.STRING
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="ttl",
            removal_policy=RemovalPolicy.DESTROY,  # For development - change to RETAIN for production
        )

        # Add permissions for S3 data sources - dynamically determined at runtime
        # This is a more permissive policy that allows the Lambda to access any S3 bucket
        # that might be used as a data source for the Glue tables
        lambda_role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"],
                resources=[
                    "arn:aws:s3:::*"  # Allow access to any S3 bucket that might be a data source
                ],
            )
        )

        # Add permissions for DynamoDB OAuth table
        lambda_role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=[
                    "dynamodb:GetItem",
                    "dynamodb:PutItem",
                    "dynamodb:UpdateItem",
                    "dynamodb:DeleteItem",
                    "dynamodb:Query",
                    "dynamodb:Scan",
                ],
                resources=[oauth_table.table_arn],
            )
        )

        # Add Secrets Manager permissions to Lambda role
        lambda_role.add_to_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=[
                    "secretsmanager:GetSecretValue",
                    "secretsmanager:DescribeSecret",
                ],
                resources=[oauth_secret_arn],
            )
        )

        # Create Lambda function
        lambda_function = _lambda.Function(
            self,
            "NLToSQLFunction",
            runtime=_lambda.Runtime.PYTHON_3_11,
            handler="main.handler",
            code=_lambda.Code.from_asset("lambda"),
            timeout=Duration.minutes(5),  # Athena queries can take time
            memory_size=1024,
            role=lambda_role,
            environment={
                "ATHENA_DATABASE": athena_database,
                "ATHENA_OUTPUT_LOCATION": athena_output_location,
                "BEDROCK_MODEL_ID": bedrock_model_id,
                "OAUTH_SECRET_ARN": oauth_secret_arn,
                "OAUTH_TABLE_NAME": oauth_table.table_name,
            },
        )

        # Grant Lambda function access to read the OAuth secret
        oauth_secret.grant_read(lambda_function)

        # Create API Gateway
        api = apigateway.RestApi(
            self,
            "NLToSQLApi",
            rest_api_name="Natural Language to SQL API",
            description="Convert natural language queries to SQL and execute against Athena",
            default_cors_preflight_options=apigateway.CorsOptions(
                allow_origins=apigateway.Cors.ALL_ORIGINS,
                allow_methods=apigateway.Cors.ALL_METHODS,
                allow_headers=[
                    "Content-Type",
                    "X-Amz-Date",
                    "Authorization",
                    "X-Api-Key",
                ],
            ),
            binary_media_types=["*/*"],
        )

        # Create Lambda integration
        lambda_integration = apigateway.LambdaIntegration(
            lambda_function,
            proxy=True,
            integration_responses=[
                apigateway.IntegrationResponse(
                    status_code="200",
                    response_parameters={
                        "method.response.header.Access-Control-Allow-Origin": "'*'"
                    },
                )
            ],
        )

        # Add {proxy+} resource to handle all routes
        proxy_resource = api.root.add_resource("{proxy+}")
        proxy_resource.add_method(
            "ANY",
            lambda_integration,
            method_responses=[
                apigateway.MethodResponse(
                    status_code="200",
                    response_parameters={
                        "method.response.header.Access-Control-Allow-Origin": True
                    },
                )
            ],
        )

        # Also add root path handling
        api.root.add_method(
            "ANY",
            lambda_integration,
            method_responses=[
                apigateway.MethodResponse(
                    status_code="200",
                    response_parameters={
                        "method.response.header.Access-Control-Allow-Origin": True
                    },
                )
            ],
        )

        # Construct API base URL for outputs
        api_base_url = (
            f"https://{api.rest_api_id}.execute-api.{self.region}.amazonaws.com/prod"
        )

        # Stack Outputs
        CfnOutput(
            self,
            "ApiGatewayUrl",
            value=api_base_url,
            description="Base URL for the API Gateway",
        )

        CfnOutput(
            self,
            "OpenAPISpecUrl",
            value=f"{api_base_url}/openapi.json",
            description="URL to get the OpenAPI specification",
        )

        CfnOutput(
            self,
            "SwaggerUIUrl",
            value=f"{api_base_url}/docs",
            description="URL for the interactive Swagger UI documentation",
        )

        CfnOutput(
            self,
            "ReDocUrl",
            value=f"{api_base_url}/redoc",
            description="URL for the ReDoc API documentation",
        )

        CfnOutput(
            self,
            "HealthCheckUrl",
            value=f"{api_base_url}/health",
            description="URL for the health check endpoint",
        )

        CfnOutput(
            self,
            "QueryEndpointUrl",
            value=f"{api_base_url}/query",
            description="URL for the main query endpoint",
        )

        CfnOutput(
            self,
            "OAuthSecretArn",
            value=oauth_secret_arn,
            description="ARN of the OAuth credentials secret in Secrets Manager",
        )

        CfnOutput(
            self,
            "OAuthClientId",
            value=client_id,
            description="OAuth client ID (also stored in Secrets Manager)",
        )

        CfnOutput(
            self,
            "OAuthAuthorizeUrl",
            value=f"{api_base_url}/authorize",
            description="URL for OAuth authorization endpoint",
        )

        CfnOutput(
            self,
            "OAuthTokenUrl",
            value=f"{api_base_url}/token",
            description="URL for OAuth token endpoint",
        )
