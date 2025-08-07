import json
import re
import os
import logging
import secrets
import time
from typing import Dict, Any, List, Set, Optional
from fastapi import FastAPI, HTTPException, Query, Request, Form, Depends, Header
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
import boto3
from botocore.exceptions import ClientError
from mangum import Mangum
from urllib.parse import urlencode, urlparse
import jwt
from datetime import datetime, timedelta, timezone

# Configure logging for better CloudWatch readability
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Check if running in Lambda to format logs appropriately
IS_LAMBDA = os.getenv("AWS_LAMBDA_FUNCTION_NAME") is not None


# Custom log function to handle both local and Lambda environments
def log_message(level, message):
    """Log messages in a consistent format that works well in CloudWatch"""
    if isinstance(message, dict) or isinstance(message, list):
        message = json.dumps(message, indent=2, default=str)

    if level == "ERROR":
        logger.error(message)
    elif level == "WARNING":
        logger.warning(message)
    else:
        logger.info(message)


app = FastAPI(
    title="Natural Language to SQL API",
    description="""
    Convert natural language queries to SQL and execute them against Amazon Athena.
    
    ## Authentication
    
    This API uses **OAuth 2.0 Authorization Code Flow** with JWT access tokens:
    
    ### Quick Start
    1. **Authorization**: Navigate to `/authorize` with your client credentials to get an authorization code
    2. **Token Exchange**: POST to `/token` with the authorization code to get an access token
    3. **API Access**: Use the JWT token in requests: `Authorization: Bearer <access_token>`
    
    ### OAuth 2.0 Flow
    ```
    GET  /authorize?client_id=...&response_type=code&redirect_uri=...
         ↓ (redirects with authorization code)
    POST /token (exchange code for access token)
         ↓ (returns JWT access token)
    POST /query (use Bearer token for API access)
    ```
    
    ## Endpoints
    
    - 🔓 `/health` - Public health check endpoint
    - 🔐 `/authorize` - OAuth 2.0 authorization endpoint  
    - 🔐 `/token` - OAuth 2.0 token exchange endpoint
    - 🔒 `/query` - **Protected** natural language query endpoint (requires valid JWT token)
    
    ## Testing
    
    Use the **"Authorize"** button above to test the OAuth 2.0 flow directly in this interface!
    """,
    version="1.0.0",
    docs_url="/docs",  # Swagger UI
    redoc_url="/redoc",  # ReDoc alternative UI
    openapi_url="/openapi.json",
)

# Global variable to store the current request's base URL
current_base_url = "http://localhost:8000"

from fastapi import Request


@app.middleware("http")
async def set_base_url_middleware(request: Request, call_next):
    global current_base_url

    if IS_LAMBDA:
        # Extract the base URL from the request headers
        host = request.headers.get("host")
        if host:
            current_base_url = f"https://{host}/prod"

    response = await call_next(request)
    return response


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    """Log all incoming requests with detailed information"""

    # Don't read the body here as it interferes with FastAPI form parsing
    # Just log that it's a POST request
    if request.method == "POST":
        body_str = "<POST body - will be parsed by endpoint>"
    else:
        body_str = "<not applicable for GET>"

    # Log comprehensive request details
    log_message(
        "INFO",
        {
            "message": "Incoming HTTP request",
            "method": request.method,
            "url": str(request.url),
            "path": request.url.path,
            "query_params": dict(request.query_params),
            "headers": dict(request.headers),
            "body": body_str,
            "client_host": request.client.host if request.client else "unknown",
        },
    )

    # Continue processing the request
    response = await call_next(request)

    # Log response details
    log_message(
        "INFO",
        {
            "message": "HTTP response",
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "response_headers": dict(response.headers),
        },
    )

    return response


# Override OpenAPI to use dynamic server URL and fix schema issues for Amazon Q Business
def custom_openapi():
    from fastapi.openapi.utils import get_openapi

    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
        openapi_version="3.0.2",  # Force OpenAPI 3.0.x instead of 3.1
    )

    # Set the server URL dynamically
    openapi_schema["servers"] = [{"url": current_base_url, "description": "API Server"}]

    # Add OAuth2 security schemes
    if "components" not in openapi_schema:
        openapi_schema["components"] = {}

    openapi_schema["components"]["securitySchemes"] = {
        "OAuth2": {
            "type": "oauth2",
            "flows": {
                "authorizationCode": {
                    "authorizationUrl": f"{current_base_url}/authorize",
                    "tokenUrl": f"{current_base_url}/token",
                    "scopes": {"read": "Read access to the API"},
                }
            },
        }
    }

    # Remove security requirements from endpoints except for /query which needs OAuth2
    for path, path_item in openapi_schema["paths"].items():
        for operation in path_item.values():
            if isinstance(operation, dict):
                # Keep security for /query and /health endpoints, remove for others
                if path not in ["/query", "/health"]:
                    operation.pop("security", None)
                else:
                    # Ensure protected endpoints have OAuth2 security
                    operation["security"] = [{"OAuth2": ["read"]}]

    return openapi_schema


app.openapi = custom_openapi

# Get configuration from environment variables
AWS_REGION = os.getenv("AWS_REGION", "us-west-2")
ATHENA_DATABASE = os.getenv("ATHENA_DATABASE")
ATHENA_OUTPUT_LOCATION = os.getenv("ATHENA_OUTPUT_LOCATION")
BEDROCK_MODEL_ID = os.getenv("BEDROCK_MODEL_ID")

# Initialize AWS clients with retry configuration
from botocore.config import Config

# Configure retry behavior for Bedrock client
bedrock_config = Config(
    retries={
        "max_attempts": 5,
        "mode": "adaptive",  # Uses exponential backoff with jitter
    }
)

bedrock_client = boto3.client(
    "bedrock-runtime", region_name=AWS_REGION, config=bedrock_config
)
athena_client = boto3.client("athena", region_name=AWS_REGION)
glue_client = boto3.client("glue", region_name=AWS_REGION)
s3_client = boto3.client("s3", region_name=AWS_REGION)
dynamodb_client = boto3.client("dynamodb", region_name=AWS_REGION)


class QueryRequest(BaseModel):
    natural_language_query: str

    class Config:
        schema_extra = {
            "example": {
                "natural_language_query": "Show me all customers who made purchases in the last 30 days"
            }
        }


from typing import List, Dict, Any


class QueryResponse(BaseModel):
    sql_query: str
    results: List[Dict[str, Any]]  # Explicitly typed as list of dictionaries
    execution_id: str
    natural_language_response: str

    class Config:
        schema_extra = {
            "example": {
                "sql_query": "SELECT * FROM customers WHERE purchase_date >= CURRENT_DATE - INTERVAL '30' DAY",
                "results": [
                    {
                        "customer_id": "123",
                        "name": "John Doe",
                        "purchase_date": "2024-01-15",
                    },
                    {
                        "customer_id": "456",
                        "name": "Jane Smith",
                        "purchase_date": "2024-01-20",
                    },
                ],
                "execution_id": "abc123-def456-ghi789",
                "natural_language_response": "I found 2 customers who made purchases in the last 30 days. John Doe (ID: 123) made a purchase on January 15th, 2024, and Jane Smith (ID: 456) made a purchase on January 20th, 2024.",
            }
        }


# Ensure the S3 path is properly formatted
if ATHENA_OUTPUT_LOCATION and ATHENA_OUTPUT_LOCATION.endswith("/"):
    # Remove trailing slash if present
    ATHENA_OUTPUT_LOCATION = ATHENA_OUTPUT_LOCATION.rstrip("/")

# Log the configuration
log_message(
    "INFO",
    {
        "message": "Lambda configuration",
        "athena_database": ATHENA_DATABASE,
        "athena_output_location": ATHENA_OUTPUT_LOCATION,
        "bedrock_model_id": BEDROCK_MODEL_ID,
        "aws_region": AWS_REGION,
    },
)


def get_oauth_credentials() -> Dict[str, str]:
    """Retrieve OAuth client credentials from Secrets Manager"""
    try:
        oauth_secret_arn = os.getenv("OAUTH_SECRET_ARN")
        if not oauth_secret_arn:
            log_message("ERROR", "OAUTH_SECRET_ARN environment variable not set")
            return {}

        secrets_client = boto3.client("secretsmanager", region_name=AWS_REGION)
        response = secrets_client.get_secret_value(SecretId=oauth_secret_arn)

        if "SecretString" in response:
            credentials = json.loads(response["SecretString"])
            log_message(
                "INFO", "Successfully retrieved OAuth credentials from Secrets Manager"
            )
            return credentials
        else:
            log_message("ERROR", "OAuth secret not found in Secrets Manager")
            return {}

    except ClientError as e:
        log_message("ERROR", f"Error retrieving OAuth credentials: {str(e)}")
        return {}
    except json.JSONDecodeError as e:
        log_message("ERROR", f"Error parsing OAuth credentials JSON: {str(e)}")
        return {}


def validate_oauth_client(client_id: str, client_secret: Optional[str] = None) -> bool:
    """Validate OAuth client credentials against Secrets Manager"""
    try:
        credentials = get_oauth_credentials()

        if not credentials:
            log_message("ERROR", "No OAuth credentials found in Secrets Manager")
            return False

        # Check if client_id matches the stored client_id
        stored_client_id = credentials.get("client_id")
        if not stored_client_id or stored_client_id != client_id:
            log_message("WARNING", f"Invalid client_id: {client_id}")
            return False

        # If client_secret is provided, validate it
        if client_secret:
            stored_secret = credentials.get("client_secret")
            # Debug: print both secrets in hex for comparison
            log_message(
                "INFO",
                f"Lambda sees client_secret (hex): {stored_secret.encode().hex() if stored_secret else None}",
            )
            log_message(
                "INFO",
                f"Received client_secret (hex): {client_secret.encode().hex() if client_secret else None}",
            )
            if not stored_secret or stored_secret != client_secret:
                log_message(
                    "WARNING", f"Invalid client_secret for client_id: {client_id}"
                )
                return False

        log_message("INFO", f"Validated OAuth client: {client_id}")
        return True

    except Exception as e:
        log_message("ERROR", f"Error validating OAuth client: {str(e)}")
        return False


def generate_authorization_code() -> str:
    """Generate a secure random authorization code"""
    return secrets.token_urlsafe(32)


def store_authorization_request(
    authorization_code: str,
    client_id: str,
    redirect_uri: str,
    scope: str,
    state: str,
    expires_in: int = 600,  # 10 minutes default
) -> bool:
    """Store authorization request in DynamoDB"""
    try:
        table_name = os.getenv("OAUTH_TABLE_NAME", "oauth-authorization-codes")
        expires_at = int(time.time()) + expires_in

        item = {
            "authorization_code": {"S": authorization_code},
            "client_id": {"S": client_id},
            "redirect_uri": {"S": redirect_uri},
            "scope": {"S": scope},
            "state": {"S": state},
            "expires_at": {"N": str(expires_at)},
            "created_at": {"N": str(int(time.time()))},
            "used": {"BOOL": False},
        }

        # Add TTL for automatic cleanup
        item["ttl"] = {"N": str(expires_at)}

        dynamodb_client.put_item(TableName=table_name, Item=item)

        log_message(
            "INFO",
            {
                "message": "Stored authorization request",
                "authorization_code": authorization_code[:8]
                + "...",  # Log partial code for security
                "client_id": client_id,
                "expires_at": expires_at,
            },
        )

        return True

    except ClientError as e:
        log_message("ERROR", f"Error storing authorization request: {str(e)}")
        return False
    except Exception as e:
        log_message(
            "ERROR", f"Unexpected error storing authorization request: {str(e)}"
        )
        return False


def validate_redirect_uri(client_id: str, redirect_uri: str) -> bool:
    """Validate redirect URI against registered URIs for the client"""
    try:
        credentials = get_oauth_credentials()

        if not credentials:
            return False

        # For now, accept any redirect URI since the CDK doesn't store registered URIs
        # In a production environment, you might want to add redirect_uris to the secret
        # or store them in a separate configuration
        log_message(
            "INFO",
            {
                "message": "Redirect URI validation skipped - accepting all URIs",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
            },
        )

        return True

    except Exception as e:
        log_message("ERROR", f"Error validating redirect_uri: {str(e)}")
        return False


def get_authorization_code(authorization_code: str) -> Optional[Dict[str, Any]]:
    """Retrieve and validate authorization code from DynamoDB"""
    try:
        table_name = os.getenv("OAUTH_TABLE_NAME", "oauth-authorization-codes")

        response = dynamodb_client.get_item(
            TableName=table_name, Key={"authorization_code": {"S": authorization_code}}
        )

        if "Item" not in response:
            log_message(
                "WARNING", f"Authorization code not found: {authorization_code[:8]}..."
            )
            return None

        item = response["Item"]

        # Check if code has expired
        expires_at = int(item["expires_at"]["N"])
        if time.time() > expires_at:
            log_message(
                "WARNING", f"Authorization code expired: {authorization_code[:8]}..."
            )
            return None

        # Check if code has been used
        if item["used"]["BOOL"]:
            log_message(
                "WARNING",
                f"Authorization code already used: {authorization_code[:8]}...",
            )
            return None

        # Mark code as used
        dynamodb_client.update_item(
            TableName=table_name,
            Key={"authorization_code": {"S": authorization_code}},
            UpdateExpression="SET #used = :used",
            ExpressionAttributeNames={"#used": "used"},
            ExpressionAttributeValues={":used": {"BOOL": True}},
        )

        # Return the authorization data
        return {
            "client_id": item["client_id"]["S"],
            "redirect_uri": item["redirect_uri"]["S"],
            "scope": item["scope"]["S"],
            "state": item["state"]["S"],
        }

    except ClientError as e:
        log_message("ERROR", f"Error retrieving authorization code: {str(e)}")
        return None
    except Exception as e:
        log_message(
            "ERROR", f"Unexpected error retrieving authorization code: {str(e)}"
        )
        return None


def generate_jwt_token(client_id: str, scope: str = "") -> str:
    """Generate JWT access token"""
    try:
        credentials = get_oauth_credentials()
        jwt_secret = credentials.get("jwt_secret")

        if not jwt_secret:
            log_message("ERROR", "JWT secret not found in credentials")
            raise ValueError("JWT secret not available")

        # Token payload
        payload = {
            "sub": client_id,  # Subject (client ID)
            "iss": "natural-language-sql-api",  # Issuer
            "aud": "natural-language-sql-api",  # Audience
            "iat": datetime.now(timezone.utc),  # Issued at
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),  # Expires in 1 hour
            "scope": scope,
            "token_type": "access_token",
        }

        # Generate JWT token
        token = jwt.encode(payload, jwt_secret, algorithm="HS256")

        log_message(
            "INFO",
            {
                "message": "Generated JWT token",
                "client_id": client_id,
                "expires_in": 3600,
            },
        )

        return token

    except Exception as e:
        log_message("ERROR", f"Error generating JWT token: {str(e)}")
        raise


def validate_jwt_token(token: str) -> Optional[Dict[str, Any]]:
    """Validate JWT token and return payload"""
    try:
        credentials = get_oauth_credentials()
        jwt_secret = credentials.get("jwt_secret")

        if not jwt_secret:
            log_message("ERROR", "JWT secret not found in credentials")
            return None

        # Decode and validate token
        payload = jwt.decode(
            token,
            jwt_secret,
            algorithms=["HS256"],
            audience="natural-language-sql-api",
            issuer="natural-language-sql-api",
        )

        # Check if token is expired
        if "exp" in payload and datetime.now(timezone.utc).timestamp() > payload["exp"]:
            log_message("WARNING", "JWT token has expired")
            return None

        log_message(
            "INFO",
            {
                "message": "JWT token validated successfully",
                "client_id": payload.get("sub"),
                "scope": payload.get("scope"),
            },
        )

        return payload

    except jwt.ExpiredSignatureError:
        log_message("WARNING", "JWT token has expired")
        return None
    except jwt.InvalidTokenError as e:
        log_message("WARNING", f"Invalid JWT token: {str(e)}")
        return None
    except Exception as e:
        log_message("ERROR", f"Error validating JWT token: {str(e)}")
        return None


def verify_token(
    authorization: str = Header(None, alias="Authorization")
) -> Dict[str, Any]:
    """
    Authorization dependency that validates JWT tokens for protected endpoints

    This function:
    1. Extracts the Bearer token from the Authorization header
    2. Validates the JWT token using the existing validation function
    3. Returns the token payload if valid
    4. Raises HTTPException if invalid or missing
    """
    try:
        # Check if Authorization header is present
        if not authorization:
            log_message("WARNING", "Missing Authorization header")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_request",
                    "error_description": "Missing Authorization header",
                },
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Extract token from Authorization header
        if not authorization.startswith("Bearer "):
            log_message("WARNING", "Invalid Authorization header format")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_request",
                    "error_description": "Invalid Authorization header format. Expected 'Bearer <token>'",
                },
                headers={"WWW-Authenticate": "Bearer"},
            )

        token = authorization[7:]  # Remove "Bearer " prefix

        if not token:
            log_message("WARNING", "Empty token in Authorization header")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_request",
                    "error_description": "Empty token in Authorization header",
                },
                headers={"WWW-Authenticate": "Bearer"},
            )

        log_message(
            "INFO",
            {
                "message": "Validating authorization token",
                "token_prefix": token[:10] + "..." if len(token) > 10 else token,
            },
        )

        # Validate JWT token
        payload = validate_jwt_token(token)

        if not payload:
            log_message("WARNING", "Token validation failed")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_token",
                    "error_description": "The access token is invalid or expired",
                },
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Check token type
        if payload.get("token_type") != "access_token":
            log_message("WARNING", f"Invalid token type: {payload.get('token_type')}")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_token",
                    "error_description": "Invalid token type",
                },
                headers={"WWW-Authenticate": "Bearer"},
            )

        log_message(
            "INFO",
            {
                "message": "Token validation successful",
                "client_id": payload.get("sub"),
                "scope": payload.get("scope"),
                "expires_at": payload.get("exp"),
            },
        )

        return payload

    except HTTPException as e:
        # Re-raise HTTP exceptions
        raise e
    except Exception as e:
        log_message("ERROR", f"Unexpected error in token verification: {str(e)}")
        raise HTTPException(
            status_code=401,
            detail={
                "error": "invalid_token",
                "error_description": "Token validation failed",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )


# Amazon Q Business compatible dependency - hides Authorization header from OpenAPI spec
def verify_token_q_business(request: Request) -> Dict[str, Any]:
    """
    Authorization dependency for Amazon Q Business compatibility
    Extracts token from Authorization header without exposing it in OpenAPI spec
    """
    authorization = request.headers.get("authorization")
    if not authorization:
        authorization = request.headers.get("Authorization")

    # Use the same validation logic as verify_token
    try:
        # Check if Authorization header is present
        if not authorization:
            log_message("WARNING", "Missing Authorization header")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_request",
                    "error_description": "Missing Authorization header",
                },
            )

        # Extract token from Authorization header
        if not authorization.startswith("Bearer "):
            log_message("WARNING", "Invalid Authorization header format")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_request",
                    "error_description": "Invalid Authorization header format. Expected 'Bearer <token>'",
                },
            )

        token = authorization[7:]  # Remove "Bearer " prefix

        if not token:
            log_message("WARNING", "Empty token in Authorization header")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_request",
                    "error_description": "Empty token in Authorization header",
                },
            )

        log_message(
            "INFO",
            {
                "message": "Validating authorization token",
                "token_prefix": token[:10] + "..." if len(token) > 10 else token,
            },
        )

        # Validate JWT token
        payload = validate_jwt_token(token)

        if not payload:
            log_message("WARNING", "Token validation failed")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_token",
                    "error_description": "The access token is invalid or expired",
                },
            )

        # Check token type
        if payload.get("token_type") != "access_token":
            log_message("WARNING", f"Invalid token type: {payload.get('token_type')}")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_token",
                    "error_description": "Invalid token type",
                },
            )

        log_message(
            "INFO",
            {
                "message": "Token validation successful",
                "client_id": payload.get("sub"),
                "scope": payload.get("scope"),
                "expires_at": payload.get("exp"),
            },
        )

        return payload

    except HTTPException as e:
        # Re-raise HTTP exceptions
        raise e
    except Exception as e:
        log_message("ERROR", f"Unexpected error in token verification: {str(e)}")
        raise HTTPException(
            status_code=401,
            detail={
                "error": "invalid_token",
                "error_description": "Token validation failed",
            },
        )


def get_s3_data_sources() -> Set[str]:
    """
    Discover S3 data sources from Glue database tables
    Returns a set of S3 bucket names used as data sources
    """
    s3_buckets = set()

    try:
        # Get all tables in the database
        response = glue_client.get_tables(DatabaseName=ATHENA_DATABASE)
        tables = response["TableList"]

        for table in tables:
            if (
                "StorageDescriptor" in table
                and "Location" in table["StorageDescriptor"]
            ):
                location = table["StorageDescriptor"]["Location"]
                if location.startswith("s3://"):
                    # Extract bucket name from s3://bucket-name/path
                    bucket_name = location.replace("s3://", "").split("/")[0]
                    s3_buckets.add(bucket_name)

        log_message("INFO", f"Discovered S3 data source buckets: {list(s3_buckets)}")
        return s3_buckets

    except ClientError as e:
        log_message("ERROR", f"Error discovering S3 data sources: {str(e)}")
        return set()


def get_table_definitions_from_glue() -> str:
    """Automatically generate table definitions from Glue catalog"""

    try:
        # Get all tables in the database
        response = glue_client.get_tables(DatabaseName=ATHENA_DATABASE)
        tables = response["TableList"]

        table_definitions = []

        for table in tables:
            table_name = table["Name"]
            columns = table["StorageDescriptor"]["Columns"]

            # Format table definition
            table_def = f"{table_name}:"

            for column in columns:
                col_name = column["Name"]
                col_type = column["Type"]

                # Convert Glue types to more readable format
                formatted_type = format_glue_type(col_type)

                # Add column description if available
                description = column.get("Comment", "")
                if description:
                    table_def += f"\n- {col_name} ({formatted_type}) - {description}"
                else:
                    table_def += f"\n- {col_name} ({formatted_type})"

            table_definitions.append(table_def)

        return "\n\n".join(table_definitions)

    except ClientError as e:
        log_message("ERROR", f"Error fetching table definitions from Glue: {str(e)}")
        # Fallback to hardcoded definitions if Glue fails
        return get_hardcoded_table_definitions()


def format_glue_type(glue_type: str) -> str:
    """Convert Glue data types to more readable format"""

    # Handle common type mappings
    type_mappings = {
        "bigint": "BIGINT",
        "int": "INT",
        "double": "DOUBLE",
        "float": "FLOAT",
        "string": "STRING",
        "varchar": "VARCHAR",
        "timestamp": "TIMESTAMP",
        "date": "DATE",
        "boolean": "BOOLEAN",
    }

    # Handle complex types
    if glue_type.startswith("array<"):
        inner_type = glue_type[6:-1]  # Remove 'array<' and '>'
        return f"ARRAY<{format_glue_type(inner_type).upper()}>"
    elif glue_type.startswith("struct<"):
        return "STRUCT"
    elif glue_type in type_mappings:
        return type_mappings[glue_type]
    else:
        return glue_type.upper()


def get_hardcoded_table_definitions() -> str:
    """Fallback hardcoded table definitions"""
    return """# No table definitions available
# Please ensure the Glue database exists and contains tables"""


def convert_nl_to_sql(natural_language: str) -> str:
    """Convert natural language to SQL using Amazon Bedrock Nova Pro"""

    # Get dynamic table definitions from Glue
    table_definitions = get_table_definitions_from_glue()

    log_message("INFO", f"Table definitions: {table_definitions}")

    system_prompt = f"""
Transform the following natural language requests into valid SQL queries. Assume a database with the following tables and columns exists:

{table_definitions}

Provide the Amazon Athena formatted SQL query that would retrieve the data based on the natural language request.
    """

    system_list = [{"text": system_prompt}]

    try:
        response = bedrock_client.invoke_model(
            modelId=BEDROCK_MODEL_ID,
            body=json.dumps(
                {
                    "messages": [
                        {"role": "user", "content": [{"text": natural_language}]}
                    ],
                    "system": system_list,
                    "inferenceConfig": {"maxTokens": 2000, "temperature": 0.1},
                }
            ),
            contentType="application/json",
        )

        response_body = json.loads(response["body"].read())
        bedrock_response = response_body["output"]["message"]["content"][0]["text"]

        # Extract SQL from the response
        sql_query = extract_sql_from_response(bedrock_response)

        return sql_query

    except ClientError as e:
        log_message("ERROR", f"Bedrock error: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Bedrock error: {str(e)}")


def convert_results_to_natural_language(
    original_query: str, sql_query: str, results: list
) -> str:
    """Convert structured query results to natural language using Amazon Bedrock"""

    log_message(
        "INFO",
        f"Converting results to natural language: {original_query}\n {sql_query} \n {results}",
    )

    prompt = f"""
    Original user question: {original_query}
    
    SQL query executed: {sql_query}
    
    Query results (JSON format): {json.dumps(results, indent=2)}
    
    Please provide a clear, conversational summary of these results in natural language.
    Focus on answering the original user's question in a human-friendly way.
    If there are no results, explain that clearly.
    Keep the response concise but informative. 
    Do not mention SQL.
    """

    try:
        response = bedrock_client.invoke_model(
            modelId=BEDROCK_MODEL_ID,
            body=json.dumps(
                {
                    "messages": [{"role": "user", "content": [{"text": prompt}]}],
                    "inferenceConfig": {"maxTokens": 1000, "temperature": 0.3},
                }
            ),
            contentType="application/json",
        )

        response_body = json.loads(response["body"].read())
        natural_response = response_body["output"]["message"]["content"][0]["text"]

        return natural_response.strip()

    except ClientError as e:
        log_message("ERROR", f"Bedrock error in natural language conversion: {str(e)}")
        # Fallback to a simple summary if Bedrock fails
        if not results:
            return "No results were found for your query."
        else:
            return f"Found {len(results)} result(s) matching your query."


def extract_sql_from_response(response: str) -> str:
    """Extract SQL query from Bedrock response"""

    # Look for ```sql ... ``` blocks and extract the SQL content
    sql_pattern = r"```sql\s*(.*?)\s*```"
    match = re.search(sql_pattern, response, re.DOTALL | re.IGNORECASE)

    if match:
        return match.group(1).strip()
    else:
        # Fallback - return the whole response if no SQL block found
        return response.strip()


def execute_athena_query(sql_query: str) -> Dict[str, Any]:
    """Execute SQL query against Athena"""

    try:
        # Log the query and configuration
        log_message(
            "INFO",
            {
                "message": "Executing Athena query",
                "sql_query": sql_query,
                "database": ATHENA_DATABASE,
                "output_location": ATHENA_OUTPUT_LOCATION,
            },
        )

        # Start query execution
        response = athena_client.start_query_execution(
            QueryString=sql_query,
            QueryExecutionContext={"Database": ATHENA_DATABASE},
            ResultConfiguration={"OutputLocation": ATHENA_OUTPUT_LOCATION},
        )

        execution_id = response["QueryExecutionId"]
        log_message("INFO", f"Query execution started with ID: {execution_id}")

        # Wait for query to complete
        max_retries = 30  # Prevent infinite loops
        retry_count = 0
        status = None
        execution_response = None

        while retry_count < max_retries:
            execution_response = athena_client.get_query_execution(
                QueryExecutionId=execution_id
            )

            status = execution_response["QueryExecution"]["Status"]["State"]
            log_message("INFO", f"Query status: {status}")

            if status in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                break

            # Wait before checking again
            import time

            time.sleep(1)
            retry_count += 1

        # Check if query completed successfully
        if status != "SUCCEEDED":
            error_reason = (
                execution_response["QueryExecution"]["Status"].get(
                    "StateChangeReason", "Unknown error"
                )
                if execution_response
                else "Query timeout or failed to get status"
            )
            log_message(
                "ERROR",
                {
                    "message": "Athena query failed",
                    "execution_id": execution_id,
                    "status": status,
                    "error_reason": error_reason,
                    "sql_query": sql_query,
                },
            )

            # Include more details in the exception
            error_detail = {
                "message": f"Query failed: {error_reason}",
                "execution_id": execution_id,
                "status": status,
                "sql_query": sql_query,
            }
            raise HTTPException(status_code=500, detail=json.dumps(error_detail))

        # Get query results
        log_message("INFO", f"Getting query results for execution ID: {execution_id}")
        results_response = athena_client.get_query_results(
            QueryExecutionId=execution_id
        )

        # Parse results
        results = []
        if "ResultSet" in results_response:
            rows = results_response["ResultSet"]["Rows"]

            if len(rows) > 0:
                # Get column names from first row
                columns = [col.get("VarCharValue", "") for col in rows[0]["Data"]]
                log_message("INFO", f"Query columns: {columns}")

                # Get data rows (skip header)
                for row in rows[1:]:
                    row_data = {}
                    for i, col in enumerate(row["Data"]):
                        row_data[columns[i]] = col.get("VarCharValue", "")
                    results.append(row_data)

        log_message("INFO", f"Query returned {len(results)} results")

        return {"results": results, "execution_id": execution_id}

    except ClientError as e:
        error_code = e.response["Error"]["Code"] if "Error" in e.response else "Unknown"
        error_message = (
            e.response["Error"]["Message"] if "Error" in e.response else str(e)
        )

        log_message(
            "ERROR",
            {
                "message": "AWS client error in Athena query execution",
                "error_code": error_code,
                "error_message": error_message,
                "sql_query": sql_query,
            },
        )

        # Include more details in the exception
        error_detail = {
            "message": f"Athena error: {error_message}",
            "error_code": error_code,
            "sql_query": sql_query,
        }
        raise HTTPException(status_code=500, detail=json.dumps(error_detail))


@app.post("/query", response_model=QueryResponse, tags=["Query"])
async def natural_language_query(
    request: QueryRequest,
    token_payload: Dict[str, Any] = Depends(verify_token_q_business),
):
    """
    Convert natural language to SQL and execute against Athena database

    This endpoint accepts a natural language query, converts it to SQL using Amazon Bedrock,
    and executes the SQL against your Athena database.

    **Authorization Required**: This endpoint requires a valid Bearer token obtained from the /token endpoint.
    Include the token in the Authorization header: `Authorization: Bearer <your_access_token>`

    - **natural_language_query**: Your question in plain English
    - Returns the generated SQL, query results, and execution ID
    """

    try:
        # Log the incoming request with client information
        log_message(
            "INFO",
            {
                "message": "Processing natural language query",
                "query": request.natural_language_query,
                "client_id": token_payload.get("sub"),
                "scope": token_payload.get("scope"),
            },
        )

        # Convert natural language to SQL
        sql_query = convert_nl_to_sql(request.natural_language_query)
        log_message("INFO", {"message": "Generated SQL query", "sql_query": sql_query})

        # Execute SQL query
        try:
            query_result = execute_athena_query(sql_query)
            log_message(
                "INFO",
                {
                    "message": "Query executed successfully",
                    "execution_id": query_result["execution_id"],
                    "result_count": len(query_result["results"]),
                },
            )
        except HTTPException as e:
            # Catch and re-raise with more context
            log_message(
                "ERROR",
                {
                    "message": "Athena query execution failed",
                    "detail": e.detail,
                    "sql_query": sql_query,
                },
            )
            raise HTTPException(
                status_code=e.status_code, detail=f"Failed to execute query: {e.detail}"
            )

        # Convert results back to natural language
        try:
            natural_response = convert_results_to_natural_language(
                request.natural_language_query, sql_query, query_result["results"]
            )
            log_message(
                "INFO",
                {
                    "message": "Generated natural language response",
                    "natural_response": natural_response,
                    "response_length": len(natural_response),
                },
            )
        except Exception as e:
            # If natural language conversion fails, use a fallback
            log_message(
                "WARNING",
                {
                    "message": "Natural language conversion failed, using fallback",
                    "error": str(e),
                },
            )
            if not query_result["results"]:
                natural_response = "No results were found for your query."
            else:
                natural_response = f"Found {len(query_result['results'])} result(s) matching your query."

        # Return the complete response
        return QueryResponse(
            sql_query=sql_query,
            results=query_result["results"],
            execution_id=query_result["execution_id"],
            natural_language_response=natural_response,
        )

    except HTTPException as e:
        # Re-raise HTTP exceptions with their original status code
        raise e
    except Exception as e:
        # For all other exceptions, log and return a 500 error
        import traceback

        error_traceback = traceback.format_exc()
        log_message(
            "ERROR",
            {
                "message": "Unhandled exception in natural language query endpoint",
                "error": str(e),
                "traceback": error_traceback,
                "query": (
                    request.natural_language_query
                    if hasattr(request, "natural_language_query")
                    else "Unknown"
                ),
            },
        )
        raise HTTPException(
            status_code=500, detail=f"An unexpected error occurred: {str(e)}"
        )


class HealthResponse(BaseModel):
    status: str
    service: str

    class Config:
        schema_extra = {
            "example": {"status": "healthy", "service": "Natural Language to SQL API"}
        }


@app.get("/health", response_model=HealthResponse, tags=["Health"])
async def health_check():
    """Health check endpoint to verify the API is running"""
    return HealthResponse(status="healthy", service="Natural Language to SQL API")


@app.get("/authorize", tags=["OAuth"], include_in_schema=False)
async def authorize(
    client_id: str = Query(..., description="OAuth client identifier"),
    response_type: str = Query(..., description="Response type, must be 'code'"),
    redirect_uri: str = Query(..., description="Redirect URI after authorization"),
    scope: str = Query("", description="Requested scopes (optional)"),
    state: str = Query(
        "", description="State parameter for CSRF protection (optional)"
    ),
):
    """
    OAuth 2.0 Authorization Endpoint

    This endpoint implements the authorization code flow:
    1. Validates the client_id and redirect_uri
    2. Generates a secure authorization code
    3. Stores the request in DynamoDB
    4. Redirects to the redirect_uri with the authorization code

    For simplicity, this implementation assumes the user is already authenticated.
    In a production environment, you would add user authentication here.
    """

    try:
        log_message(
            "INFO",
            {
                "message": "Processing OAuth authorization request",
                "client_id": client_id,
                "response_type": response_type,
                "redirect_uri": redirect_uri,
                "scope": scope,
            },
        )

        # Validate response_type
        if response_type != "code":
            error_params = {
                "error": "unsupported_response_type",
                "error_description": "Only 'code' response type is supported",
            }
            if state:
                error_params["state"] = state

            error_url = f"{redirect_uri}?{urlencode(error_params)}"
            log_message("ERROR", f"Invalid response_type: {response_type}")
            return RedirectResponse(url=error_url, status_code=302)

        # Validate client_id
        if not validate_oauth_client(client_id):
            error_params = {
                "error": "invalid_client",
                "error_description": "Invalid client_id",
            }
            if state:
                error_params["state"] = state

            error_url = f"{redirect_uri}?{urlencode(error_params)}"
            log_message("ERROR", f"Invalid client_id: {client_id}")
            return RedirectResponse(url=error_url, status_code=302)

        # Validate redirect_uri
        if not validate_redirect_uri(client_id, redirect_uri):
            error_params = {
                "error": "invalid_request",
                "error_description": "Invalid redirect_uri",
            }
            if state:
                error_params["state"] = state

            error_url = f"{redirect_uri}?{urlencode(error_params)}"
            log_message("ERROR", f"Invalid redirect_uri: {redirect_uri}")
            return RedirectResponse(url=error_url, status_code=302)

        # Generate authorization code
        authorization_code = generate_authorization_code()

        # Store authorization request in DynamoDB
        if not store_authorization_request(
            authorization_code=authorization_code,
            client_id=client_id,
            redirect_uri=redirect_uri,
            scope=scope,
            state=state,
        ):
            error_params = {
                "error": "server_error",
                "error_description": "Failed to process authorization request",
            }
            if state:
                error_params["state"] = state

            error_url = f"{redirect_uri}?{urlencode(error_params)}"
            log_message("ERROR", "Failed to store authorization request")
            return RedirectResponse(url=error_url, status_code=302)

        # Build success redirect URL
        success_params = {"code": authorization_code}
        if state:
            success_params["state"] = state

        success_url = f"{redirect_uri}?{urlencode(success_params)}"

        log_message(
            "INFO",
            {
                "message": "Authorization successful",
                "client_id": client_id,
                "authorization_code": authorization_code[:8]
                + "...",  # Log partial code
                "redirect_uri": redirect_uri,
            },
        )

        # Return redirect response
        return RedirectResponse(url=success_url, status_code=302)

    except HTTPException as e:
        # Re-raise HTTP exceptions (including our redirects)
        raise e
    except Exception as e:
        # Handle unexpected errors
        import traceback

        error_traceback = traceback.format_exc()
        log_message(
            "ERROR",
            {
                "message": "Unexpected error in authorization endpoint",
                "error": str(e),
                "traceback": error_traceback,
            },
        )

        error_params = {
            "error": "server_error",
            "error_description": "An unexpected error occurred",
        }
        if state:
            error_params["state"] = state

        error_url = f"{redirect_uri}?{urlencode(error_params)}"
        return RedirectResponse(url=error_url, status_code=302)


# Pydantic models for request/response
class TokenRequest(BaseModel):
    grant_type: str
    code: str
    redirect_uri: str
    client_id: str
    client_secret: str

    class Config:
        schema_extra = {
            "example": {
                "grant_type": "authorization_code",
                "code": "auth_code_from_authorize_endpoint",
                "redirect_uri": "https://your-app.com/callback",
                "client_id": "your_client_id",
                "client_secret": "your_client_secret",
            }
        }


class TokenResponse(BaseModel):
    access_token: str
    token_type: str
    expires_in: int
    scope: str

    class Config:
        schema_extra = {
            "example": {
                "access_token": "jwt-access-token-here",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "read",
            }
        }


@app.post(
    "/token", response_model=TokenResponse, tags=["OAuth"], include_in_schema=False
)
async def token(
    request: Request,
    grant_type: str = Form(...),
    code: str = Form(...),
    redirect_uri: str = Form(...),
):
    """
    OAuth 2.0 Token Endpoint

    This endpoint exchanges an authorization code for an access token using form data:
    1. Validates the authorization code
    2. Validates client credentials
    3. Generates JWT access token
    4. Returns token response

    **Request Body (JSON)**:
    - **grant_type**: Must be "authorization_code"
    - **code**: Authorization code from /authorize endpoint
    - **redirect_uri**: Must match the one used in authorization
    - **client_id**: OAuth client identifier
    - **client_secret**: OAuth client secret

    **Content-Type**: application/x-www-form-urlencoded
    """

    log_message("INFO", {"message": "Inside of /token"})

    try:
        # Extract client credentials from Basic Auth header
        import base64

        authorization_header = request.headers.get("authorization")
        if not authorization_header or not authorization_header.startswith("Basic "):
            log_message("ERROR", "Missing or invalid Authorization header")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_client",
                    "error_description": "Missing or invalid Authorization header",
                },
            )

        try:
            # Decode Basic Auth credentials
            encoded_credentials = authorization_header.replace("Basic ", "")
            decoded_credentials = base64.b64decode(encoded_credentials).decode("utf-8")
            client_id, client_secret = decoded_credentials.split(":", 1)
        except Exception as e:
            log_message("ERROR", f"Failed to decode Basic Auth credentials: {str(e)}")
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_client",
                    "error_description": "Invalid Basic Auth credentials format",
                },
            )

        log_message(
            "INFO",
            {
                "message": "Processing OAuth token request",
                "grant_type": grant_type,
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code[:8] + "...",  # Log partial code for security
            },
        )

        # Validate grant_type
        if grant_type != "authorization_code":
            log_message("ERROR", f"Invalid grant_type: {grant_type}")
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "unsupported_grant_type",
                    "error_description": "Only 'authorization_code' grant type is supported",
                },
            )

        # Validate client credentials
        if not validate_oauth_client(client_id, client_secret):
            log_message(
                "ERROR", f"Invalid client credentials for client_id: {client_id}"
            )
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "invalid_client",
                    "error_description": "Invalid client credentials",
                },
            )

        # Retrieve and validate authorization code
        auth_data = get_authorization_code(code)
        if not auth_data:
            log_message(
                "ERROR", f"Invalid or expired authorization code: {code[:8]}..."
            )
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_grant",
                    "error_description": "Invalid or expired authorization code",
                },
            )

        # Validate client_id matches the one in authorization code
        if auth_data["client_id"] != client_id:
            log_message(
                "ERROR", f"Client ID mismatch: {client_id} != {auth_data['client_id']}"
            )
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_grant",
                    "error_description": "Client ID mismatch",
                },
            )

        # Validate redirect_uri matches the one in authorization code
        if auth_data["redirect_uri"] != redirect_uri:
            log_message(
                "ERROR",
                f"Redirect URI mismatch: {redirect_uri} != {auth_data['redirect_uri']}",
            )
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_grant",
                    "error_description": "Redirect URI mismatch",
                },
            )

        # Generate JWT access token
        access_token = generate_jwt_token(client_id, auth_data["scope"])

        log_message(
            "INFO",
            {
                "message": "Token exchange successful",
                "client_id": client_id,
                "scope": auth_data["scope"],
            },
        )

        # Return token response
        return TokenResponse(
            access_token=access_token,
            token_type="Bearer",
            expires_in=3600,  # 1 hour
            scope=auth_data["scope"],
        )

    except HTTPException as e:
        # Re-raise HTTP exceptions
        raise e
    except Exception as e:
        # Handle unexpected errors
        import traceback

        error_traceback = traceback.format_exc()
        log_message(
            "ERROR",
            {
                "message": "Unexpected error in token endpoint",
                "error": str(e),
                "traceback": error_traceback,
            },
        )

        raise HTTPException(
            status_code=500,
            detail={
                "error": "server_error",
                "error_description": "An unexpected error occurred",
            },
        )


# Lambda handler
handler = Mangum(app, lifespan="off")

if __name__ == "__main__":
    import uvicorn

    print("Starting server...")
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
