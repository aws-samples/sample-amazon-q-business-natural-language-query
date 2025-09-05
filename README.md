# Natural Language to SQL API - Amazon Q Business Custom Plugin

This project provides a production-ready API that converts natural language queries to SQL and executes them against Amazon Athena. It's designed to work as a custom plugin for Amazon Q Business, enabling users to query their data using natural language through the Q Business interface.

## Features

- **Natural Language Processing**: Convert natural language to SQL using Amazon Bedrock Nova Pro
- **SQL Execution**: Execute SQL queries against Amazon Athena with automatic retry logic
- **OAuth 2.0 Authentication**: Complete OAuth authorization code flow with JWT access tokens
- **Automatic Schema Discovery**: Dynamic table schema discovery from AWS Glue Data Catalog
- **Interactive Documentation**: Swagger UI and ReDoc for API exploration
- **Production Ready**: Comprehensive error handling, logging, and monitoring
- **Amazon Q Business Integration**: Works seamlessly as a custom plugin
- **Automated Testing**: Complete test suite for OAuth flow and API endpoints

## Architecture

![architecture diagram](/images/natural-language-arch.drawio.png)

## Prerequisites

- AWS Account with appropriate permissions
- Python 3.11 or higher
- AWS CDK installed
- Docker (for cross-platform Lambda packaging)
- jq (for testing script)

## Configuration

The deployment requires the following environment variables:

| Variable | Description | Example |
|----------|-------------|---------|
| `ATHENA_DATABASE` | The name of your Athena database | `my-database` |
| `ATHENA_OUTPUT_LOCATION` | S3 location for Athena query results | `s3://my-athena-results` |
| `BEDROCK_MODEL_ID` | The Bedrock model ID to use | `us.amazon.nova-pro-v1:0` |
| `AMAZON_Q_WEB_URI` | Amazon Q Business Web Experience URI | `https://your-app.chat.qbusiness.us-west-2.on.aws` |
| `AWS_REGION` | AWS region to deploy to (optional, defaults to us-west-2) | `us-west-2` |

### Environment Configuration

You can configure your environment variables in two ways:

**Option 1: Copy and edit the example file**
```bash
cp .env.example .env
# Edit .env with your values
nano .env
# Source the environment
source .env
```

**Option 2: Export variables directly**
```bash
export ATHENA_DATABASE=my-database
export ATHENA_OUTPUT_LOCATION=s3://my-athena-results
export BEDROCK_MODEL_ID=us.amazon.nova-pro-v1:0
export AMAZON_Q_WEB_URI=https://your-app.chat.qbusiness.us-west-2.on.aws
export AWS_REGION=us-west-2
```

## Deployment

1. Set the required environment variables (using either method above)

2. Run the deployment script:

```bash
chmod +x deploy.sh
./deploy.sh
```

The script will:
- Install required dependencies with correct architecture (x86_64)
- Package the Lambda function
- Deploy the CDK stack with all resources
- Output the API endpoints and OAuth credentials

## Recent Updates

### OAuth 2.0 Implementation Improvements

- **Proper HTTP Redirects**: Fixed `/authorize` endpoint to use `RedirectResponse` instead of HTTP exceptions
- **Basic Authentication Support**: Updated `/token` endpoint to handle client credentials via HTTP Basic Auth (OAuth 2.0 standard)
- **Request Body Parsing**: Fixed middleware conflict that prevented form data parsing
- **OpenAPI Integration**: Added OAuth2 security schemes while keeping auth endpoints hidden from schema
- **Automatic Redirect URI**: Added `AMAZON_Q_WEB_URI` environment variable for automatic redirect URI configuration

### Security and Compliance

- **JWT Token Updates**: Replaced deprecated `datetime.utcnow()` with timezone-aware `datetime.now(timezone.utc)`
- **Error Handling**: Improved error handling in authorization flow with proper OAuth 2.0 error responses
- **Request Logging**: Added comprehensive request logging middleware for debugging
- **Schema Validation**: Fixed unbound variables and added proper null checks

## OAuth 2.0 Authentication

The API implements a complete OAuth 2.0 authorization code flow:

### Components

- **OAuth Credentials**: Auto-generated and stored in AWS Secrets Manager (includes redirect_uri)
- **Authorization Codes**: Stored in DynamoDB with 10-minute expiration
- **JWT Access Tokens**: HMAC-SHA256 signed with 1-hour expiration
- **Automatic Cleanup**: DynamoDB TTL removes expired codes
- **Redirect URI Management**: Automatically configured from AMAZON_Q_WEB_URI

### Endpoints

- **`/authorize`**: OAuth authorization endpoint (returns authorization code) - Hidden from OpenAPI spec
- **`/token`**: Token exchange endpoint (returns JWT access token) - Hidden from OpenAPI spec

**Note**: The `/authorize` and `/token` endpoints are excluded from the OpenAPI specification but included in the OAuth2 security scheme configuration for proper documentation.

### Example OAuth Flow

```bash
# Step 1: Get authorization code
curl "https://your-api.amazonaws.com/prod/authorize?client_id=YOUR_CLIENT_ID&response_type=code&redirect_uri=https://example.com/callback&state=random-state"

# Step 2: Exchange code for token (using Basic Auth for client credentials)
curl -X POST "https://your-api.amazonaws.com/prod/token" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -H "Authorization: Basic $(echo -n 'YOUR_CLIENT_ID:YOUR_CLIENT_SECRET' | base64)" \
  -d "grant_type=authorization_code" \
  -d "code=AUTHORIZATION_CODE" \
  -d "redirect_uri=https://example.com/callback"

# Step 3: Use access token
curl -X POST "https://your-api.amazonaws.com/prod/query" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN" \
  -d '{"natural_language_query": "Show me all customers from last month"}'
```

## Testing

### Automated Test Suite

A comprehensive testing script is included to test the complete OAuth flow:

```bash
# Make the script executable
chmod +x test_oauth.sh

# Run the complete test suite
./test_oauth.sh

# Or specify a stack name
./test_oauth.sh YourStackName
```

### What the Test Script Does

1. **Auto-Discovery**: Finds your CDK stack automatically
2. **Credential Retrieval**: Gets OAuth credentials from Secrets Manager
3. **OAuth Flow Testing**:
   - Tests `/authorize` endpoint
   - Extracts authorization code
   - Tests `/token` endpoint
   - Validates JWT token
4. **Protected Endpoint Testing**: Tests `/query` with access token
5. **Comprehensive Debugging**: Hex dumps, timing, and detailed logging

### Test Output

The script provides detailed debug information:
- HTTP status codes and responses
- Authorization code extraction (with hex dump)
- Token validation and parsing
- Query execution timing and results

## API Endpoints

After deployment, the following endpoints will be available:

| Endpoint | Method | Purpose | Authentication |
|----------|--------|---------|---------------|
| `/health` | GET | Health check | None |
| `/authorize` | GET | OAuth authorization | None |
| `/token` | POST | Token exchange | Client credentials |
| `/query` | POST | Natural language queries | Bearer token |
| `/docs` | GET | Swagger UI | None |
| `/redoc` | GET | ReDoc documentation | None |
| `/openapi.json` | GET | OpenAPI specification | None |

## How It Works

### 1. Authentication Flow

```
User → /authorize → Authorization Code → /token → JWT Access Token → /query
```

### 2. Query Processing

1. **JWT Validation**: Validates the access token
2. **Schema Discovery**: Retrieves table schemas from Glue Data Catalog
3. **NL to SQL**: Uses Bedrock to convert natural language to SQL
4. **Query Execution**: Executes SQL against Athena with retry logic
5. **Result Processing**: Converts results back to natural language
6. **Response**: Returns structured data and natural language summary

### 3. Security Features

- **JWT Token Validation**: HMAC-SHA256 signed tokens
- **Authorization Code Security**: One-time use, 10-minute expiration
- **Secrets Management**: OAuth credentials in Secrets Manager
- **Least Privilege IAM**: Minimal required permissions
- **Request Rate Limiting**: Bedrock throttling with exponential backoff

## Security

### IAM Permissions

The Lambda function has permissions to:
- Invoke Bedrock models (with retry logic)
- Execute Athena queries
- Access Glue metadata
- Read/write to Athena results bucket
- Read from S3 data source buckets
- Access DynamoDB for OAuth codes
- Read OAuth credentials from Secrets Manager

### OAuth Security

- **Auto-generated secrets**: 256-bit client secrets and JWT signing keys
- **Short-lived tokens**: 10-minute auth codes, 1-hour access tokens
- **One-time use**: Authorization codes are invalidated after use
- **Secure storage**: All secrets in AWS Secrets Manager

## Amazon Q Business Integration

Amazon Q Business supports custom plugins with OAuth 2.0 authentication, allowing secure integration with third-party APIs. This implementation follows AWS best practices for OAuth credential management and token exchange.

### How Amazon Q Business Handles OAuth Authentication

#### OAuth Flow Overview
```
Q Business → /authorize → Authorization Code → /token (Basic Auth) → Access Token → API Calls
```

#### Complete OAuth 2.0 Flow Diagram

```mermaid
sequenceDiagram
    participant User as Q Business User
    participant QB as Amazon Q Business
    participant API as Lambda API
    participant SM as Secrets Manager
    participant DB as DynamoDB

    Note over User, DB: OAuth 2.0 Authorization Code Flow

    User->>QB: Ask natural language question
    QB->>API: GET /authorize?client_id=...&response_type=code&redirect_uri=...
    
    API->>SM: Validate client_id
    SM-->>API: Client credentials
    API->>API: Validate client_id exists
    
    API->>API: Generate authorization code
    API->>DB: Store auth code (10min expiry)
    DB-->>API: Stored successfully
    
    API-->>QB: 302 Redirect with authorization code
    
    Note over QB, API: Token Exchange with Client Secret Validation
    
    QB->>API: POST /token<br/>Authorization: Basic base64(client_id:client_secret)<br/>Body: grant_type=authorization_code&code=...&redirect_uri=...
    
    API->>API: Extract client_id:client_secret from Basic Auth header
    API->>SM: Get stored client_secret for validation
    SM-->>API: Client credentials (same secret Q Business uses)
    API->>API: Validate client_secret matches stored value
    
    API->>DB: Retrieve & validate authorization code
    DB-->>API: Authorization code details
    API->>DB: Mark authorization code as used
    
    API->>API: Generate JWT access token<br/>(signed with jwt_secret from Secrets Manager)
    API-->>QB: Access token response
    
    Note over QB, API: Protected API Calls
    
    QB->>API: POST /query<br/>Authorization: Bearer <access_token><br/>Body: {"natural_language_query": "..."}
    
    API->>API: Validate JWT signature & expiration
    API->>API: Process natural language query
    API-->>QB: Query results + natural language response
    
    QB-->>User: Natural language answer
```

**Key Security Points:**
- **Client Secret Validation**: The Lambda validates the same client secret that Amazon Q Business uses, ensuring both parties authenticate with identical credentials stored in Secrets Manager
- **JWT Signing**: Access tokens are signed with a separate `jwt_secret` also stored in Secrets Manager
- **One-time Use**: Authorization codes are marked as used after token exchange
- **Time-based Expiry**: Authorization codes expire in 10 minutes, access tokens in 1 hour

#### Token Exchange Process
When Amazon Q Business exchanges an authorization code for an access token, it follows the OAuth 2.0 standard by:

1. **Basic Authentication**: Sends client credentials via HTTP Basic Auth header
   ```
   Authorization: Basic base64(client_id:client_secret)
   ```

2. **Form Data**: Sends OAuth parameters in the request body as `application/x-www-form-urlencoded`:
   ```
   grant_type=authorization_code
   code=AUTHORIZATION_CODE
   redirect_uri=https://your-q-app.chat.qbusiness.region.on.aws/oauth/callback
   ```

#### Lambda Validation Process
When the Lambda receives the token request, it performs these validation steps:

1. **Extract Credentials**: Decodes the Basic Auth header to get `client_id` and `client_secret`
2. **Fetch from Secrets Manager**: Retrieves the stored OAuth credentials using the `client_id`
3. **Validate Client Secret**: **Compares the received `client_secret` with the exact same secret stored in Secrets Manager that Amazon Q Business was configured to use**
4. **Validate Authorization Code**: Checks the authorization code in DynamoDB (expiry, usage status)
5. **Generate JWT**: Creates access token signed with the separate `jwt_secret` from Secrets Manager
6. **Mark Code Used**: Invalidates the authorization code to prevent reuse

This ensures that both Amazon Q Business and your Lambda API authenticate using identical credentials from the same Secrets Manager secret.


### Client Credentials in AWS Secrets Manager

Amazon Q Business requires OAuth client credentials to be stored in AWS Secrets Manager with specific permissions.

#### Secret Structure
Your deployment automatically creates a secret with this structure:
```json
{
  "client_id": "example-guid-here",
  "client_secret": "example-secret-here",
  "jwt_secret": "signing-key-for-tokens",
  "redirect_uri": "https://your-q-app.chat.qbusiness.region.on.aws/oauth/callback",
  "created_at": "2024-01-01T00:00:00Z",
  "description": "OAuth client credentials for API authentication"
}
```

#### Service Role Requirements
Amazon Q Business assumes an IAM role to access your Secrets Manager secret. The role needs these permissions:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AllowQBusinessToGetSecretValue",
      "Effect": "Allow",
      "Action": [
        "secretsmanager:GetSecretValue"
      ],
      "Resource": [
        "arn:aws:secretsmanager:REGION:ACCOUNT:secret:SECRET_NAME-*"
      ]
    }
  ]
}
```

### Step 1: Get Your API Details

After deployment, you'll have:
- **API Base URL**: Your API Gateway endpoint
- **Client ID**: From the OAuth secret in Secrets Manager
- **Client Secret**: From the OAuth secret in Secrets Manager
- **Secret ARN**: For configuring the Q Business service role

### Step 2: Configure Q Business Plugin

1. **Navigate to Q Business Console**:
   - Go to AWS Console → Amazon Q Business
   - Select your application → Actions → Plugins

2. **Create Custom Plugin**:
   - Plugin name: "Natural Language SQL Query"
   - Plugin type: Custom
   - API schema: Use `/openapi.json` endpoint from your deployment
   - Authentication: Choose "Authentication required"

3. **Configure OAuth 2.0**:
   - **Authentication type**: OAuth 2.0
   - **Authorization URL**: `{API_BASE_URL}/authorize`
   - **Token URL**: `{API_BASE_URL}/token`
   - **Client credentials secret**: Select your Secrets Manager secret
   - **Service role**: Create new or use existing role with Secrets Manager permissions

4. **Service Role Configuration**:
   ```bash
   # Create service role for Q Business (if creating new)
   aws iam create-role --role-name QBusinessPluginRole \
     --assume-role-policy-document '{
       "Version": "2012-10-17",
       "Statement": [{
         "Effect": "Allow",
         "Principal": {"Service": "qbusiness.amazonaws.com"},
         "Action": "sts:AssumeRole"
       }]
     }'
   
   # Attach Secrets Manager permissions
   aws iam put-role-policy --role-name QBusinessPluginRole \
     --policy-name SecretsManagerAccess \
     --policy-document '{
       "Version": "2012-10-17",
       "Statement": [{
         "Effect": "Allow",
         "Action": ["secretsmanager:GetSecretValue"],
         "Resource": "arn:aws:secretsmanager:REGION:ACCOUNT:secret:SECRET_NAME-*"
       }]
     }'
   ```

### Step 3: Plugin Configuration Details

Amazon Q Business will automatically handle:
- **Redirect URI**: Set to `{AMAZON_Q_WEB_URI}/oauth/callback`
- **OAuth Flow**: Authorization code flow with PKCE (if supported)
- **Token Caching**: Access tokens cached for subsequent API calls
- **Token Refresh**: Automatic token refresh when expired

### Step 4: Test Integration

Use the Q Business interface to ask questions like:
- "Show me all customers from last month"
- "What are the top 10 products by sales?"
- "Find all orders with high value in the past week"

### OAuth 2.0 Compliance Notes

This implementation follows OAuth 2.0 RFC 6749 standards:
- **Client Authentication**: Supports `client_secret_basic` (HTTP Basic Auth)
- **Authorization Code Flow**: Standard authorization code grant type
- **Token Format**: JWT access tokens with HMAC-SHA256 signing
- **Redirect URI Validation**: Strict redirect URI matching
- **State Parameter**: CSRF protection support

## Monitoring and Debugging

### CloudWatch Logs

All components provide detailed logging:
- **Lambda Function**: Request/response logging with timing
- **OAuth Flow**: Authorization and token exchange details
- **Bedrock Calls**: Model invocation and retry attempts
- **Athena Queries**: SQL execution and result processing

### Debug Features

- **Hex Dumps**: For debugging encoding issues
- **Request Timing**: Performance monitoring
- **Error Details**: Comprehensive error messages
- **Retry Logic**: Automatic handling of throttling

## Troubleshooting

### Common Issues

1. **OAuth Flow Fails**:
   ```bash
   # Check client credentials
   aws secretsmanager get-secret-value --secret-id YOUR_SECRET_ARN
   
   # Run test script with debug
   ./test_oauth.sh YourStackName
   ```

2. **Query Timeouts**:
   - Athena queries can take 10-30+ seconds
   - The test script waits up to 2 minutes
   - Check CloudWatch logs for execution details

3. **Bedrock Throttling**:
   - Automatic retry with exponential backoff
   - Monitor CloudWatch logs for retry attempts

### Test Script Debugging

The test script provides extensive debugging:
- All HTTP requests and responses
- Authorization code extraction in hex
- Token validation and parsing
- Complete curl commands for manual testing

## Local Development

To run the API locally:

```bash
cd lambda
pip install -r requirements.txt
export ATHENA_DATABASE=your-database
export ATHENA_OUTPUT_LOCATION=s3://your-bucket
export BEDROCK_MODEL_ID=us.amazon.nova-pro-v1:0
export AMAZON_Q_WEB_URI=https://your-app.chat.qbusiness.us-west-2.on.aws
python main.py
```

The API will be available at http://localhost:8000

## Performance and Scalability

### Optimizations

- **Bedrock Retry Logic**: Exponential backoff for throttling
- **Efficient Lambda Packaging**: Only required dependencies
- **Athena Query Optimization**: Automatic table schema discovery
- **JWT Token Caching**: Stateless token validation

### Limitations

- **Athena Query Time**: 30 seconds typical, 5 minutes maximum
- **Bedrock Rate Limits**: Automatically handled with retries
- **Lambda Timeout**: 5 minutes maximum execution time

## License

This project is licensed under the MIT License - see the LICENSE file for details.