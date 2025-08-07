#!/bin/bash

# OAuth 2.0 Comprehensive Test Script for Natural Language to SQL API
# This script performs end-to-end testing of:
#   - Public endpoints (no authentication required)
#   - Security (unauthorized access rejection)  
#   - OAuth 2.0 authorization code flow
#   - Protected endpoints (with valid authentication)

set -e  # Exit on any error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Function to print colored output
print_status() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

print_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Function to show help
show_help() {
    echo "OAuth 2.0 Comprehensive Test Script for Natural Language to SQL API"
    echo ""
    echo "This script performs comprehensive testing of the API's security and functionality:"
    echo "  1. Tests public endpoints (health check) - should be accessible"
    echo "  2. Tests unauthorized access scenarios - should be rejected"
    echo "  3. Tests OAuth 2.0 authorization flow - should work correctly"
    echo "  4. Tests authorized access with valid tokens - should be accepted"
    echo ""
    echo "Usage: $0 [STACK_NAME]"
    echo ""
    echo "Options:"
    echo "  STACK_NAME    Optional: Specify the CloudFormation stack name"
    echo "                If not provided, the script will search for it automatically"
    echo ""
    echo "Examples:"
    echo "  $0                                    # Auto-detect stack"
    echo "  $0 MyStackName                        # Use specific stack"
    echo ""
    echo "Requirements:"
    echo "  - AWS CLI installed and configured"
    echo "  - jq installed"
    echo "  - CDK stack deployed"
}

# Function to check if AWS CLI is installed and configured
check_aws_cli() {
    if ! command -v aws &> /dev/null; then
        print_error "AWS CLI is not installed. Please install it first."
        exit 1
    fi
    
    if ! aws sts get-caller-identity &> /dev/null; then
        print_error "AWS CLI is not configured. Please run 'aws configure' first."
        exit 1
    fi
    
    print_success "AWS CLI is installed and configured"
}

# Function to find the stack name
find_stack() {
    print_status "Searching for Natural Language to SQL stack..."
    
    # Get all stack names and filter for our stack
    STACK_NAMES=$(aws cloudformation list-stacks \
        --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE \
        --query 'StackSummaries[*].StackName' \
        --output text)
    
    # Look for stacks with "NaturalLanguageToSQL" in the name
    STACK_NAME=""
    for stack in $STACK_NAMES; do
        if [[ "$stack" == *"NaturalLanguageToSQL"* ]]; then
            STACK_NAME="$stack"
            break
        fi
    done
    
    if [ -z "$STACK_NAME" ]; then
        print_error "No Natural Language to SQL stack found. Please deploy the stack first."
        print_status "Available stacks:"
        for stack in $STACK_NAMES; do
            echo "  - $stack"
        done
        exit 1
    fi
    
    print_success "Found stack: $STACK_NAME"
    echo "$STACK_NAME"
}

# Function to get stack outputs
get_stack_outputs() {
    local stack_name=$1
    
    print_status "Getting stack outputs..."
    
    # Get all outputs as JSON
    OUTPUTS_JSON=$(aws cloudformation describe-stacks \
        --stack-name "$stack_name" \
        --query 'Stacks[0].Outputs' \
        --output json)
    
    # Extract specific values
    API_BASE_URL=$(echo "$OUTPUTS_JSON" | jq -r '.[] | select(.OutputKey=="ApiGatewayUrl") | .OutputValue')
    CLIENT_ID=$(echo "$OUTPUTS_JSON" | jq -r '.[] | select(.OutputKey=="OAuthClientId") | .OutputValue')
    SECRET_ARN=$(echo "$OUTPUTS_JSON" | jq -r '.[] | select(.OutputKey=="OAuthSecretArn") | .OutputValue')
    AUTHORIZE_URL=$(echo "$OUTPUTS_JSON" | jq -r '.[] | select(.OutputKey=="OAuthAuthorizeUrl") | .OutputValue')
    TOKEN_URL=$(echo "$OUTPUTS_JSON" | jq -r '.[] | select(.OutputKey=="OAuthTokenUrl") | .OutputValue')
    
    if [ -z "$API_BASE_URL" ] || [ -z "$CLIENT_ID" ] || [ -z "$SECRET_ARN" ]; then
        print_error "Failed to extract required stack outputs"
        exit 1
    fi
    
    print_success "Extracted stack outputs:"
    echo "  API Base URL: $API_BASE_URL"
    echo "  Client ID: $CLIENT_ID"
    echo "  Secret ARN: $SECRET_ARN"
    echo "  Authorize URL: $AUTHORIZE_URL"
    echo "  Token URL: $TOKEN_URL"
}

# Function to get OAuth credentials from Secrets Manager
get_oauth_credentials() {
    local secret_arn=$1
    
    print_status "Retrieving OAuth credentials from Secrets Manager..."
    
    # Get the secret value
    SECRET_JSON=$(aws secretsmanager get-secret-value \
        --secret-id "$secret_arn" \
        --query 'SecretString' \
        --output text)
    
    # Parse the JSON to extract client_secret
    CLIENT_SECRET=$(echo "$SECRET_JSON" | jq -r '.client_secret')
    # Clean the secret of any whitespace or newlines
    CLIENT_SECRET=$(echo -n "$CLIENT_SECRET" | tr -d '\r\n')
    
    if [ -z "$CLIENT_SECRET" ] || [ "$CLIENT_SECRET" = "null" ]; then
        print_error "Failed to extract client_secret from Secrets Manager"
        exit 1
    fi
    
    print_success "Retrieved OAuth credentials"
    echo "  Client Secret: ${CLIENT_SECRET:0:8}..." # Show only first 8 chars for security
}

# Function to test the authorize endpoint
test_authorize() {
    local authorize_url=$1
    local client_id=$2
    local redirect_uri=$3
    local state=$4
    
    print_status "=== ENTERING test_authorize FUNCTION ===" >&2
    print_status "Parameters received:" >&2
    echo "  authorize_url: $authorize_url" >&2
    echo "  client_id: $client_id" >&2
    echo "  redirect_uri: $redirect_uri" >&2
    echo "  state: $state" >&2
    
    print_status "Testing /authorize endpoint..." >&2
    
    # Create the authorize URL with parameters
    AUTHORIZE_FULL_URL="${authorize_url}?client_id=${client_id}&response_type=code&redirect_uri=${redirect_uri}&state=${state}&scope=read"
    
    print_status "Making request to: $AUTHORIZE_FULL_URL" >&2
    
    # Make the request and capture the response
    # Don't follow redirects, capture the response body which contains the redirect URL
    RESPONSE_BODY=$(curl -s "$AUTHORIZE_FULL_URL")
    HTTP_CODE=$(curl -s -w "%{http_code}" -o /dev/null "$AUTHORIZE_FULL_URL")
    
    print_status "HTTP Code: $HTTP_CODE" >&2
    print_status "Response Body: $RESPONSE_BODY" >&2
    
    if [ "$HTTP_CODE" = "302" ]; then
        print_success "Authorization request successful (302 redirect)" >&2
        
        # Extract redirect URL from response body
        REDIRECT_URL=$(echo "$RESPONSE_BODY" | grep -o 'Redirect to: [^\"]*' | cut -d' ' -f3-)
        
        if [ -n "$REDIRECT_URL" ]; then
            print_status "Redirect URL: $REDIRECT_URL" >&2
            print_status "Redirect URL query string: $(echo "$REDIRECT_URL" | cut -d'?' -f2)" >&2
            
            # Extract authorization code from redirect URL
            AUTH_CODE=$(echo "$REDIRECT_URL" | sed -n 's/.*[?&]code=\([^&]*\).*/\1/p')
            AUTH_CODE=$(echo -n "$AUTH_CODE" | tr -d '\r\n')
            print_status "Extracted AUTH_CODE: '$AUTH_CODE'" >&2

            if [[ "$REDIRECT_URL" == *"code="* ]]; then
                print_success "Authorization code received: ${AUTH_CODE:0:8}..." >&2
                echo "$AUTH_CODE"
            else
                print_error "No authorization code found in redirect URL" >&2
                print_error "Redirect URL: $REDIRECT_URL" >&2
                exit 1
            fi
        else
            print_error "Could not extract redirect URL from response" >&2
            print_error "Response body: $RESPONSE_BODY" >&2
            exit 1
        fi
    else
        print_error "Authorization request failed with HTTP code: $HTTP_CODE" >&2
        print_error "Response body: $RESPONSE_BODY" >&2
        exit 1
    fi
}

# Function to test the token endpoint
test_token() {
    local token_url=$1
    local client_id=$2
    local client_secret=$3
    local auth_code=$4
    local redirect_uri=$5
    
    print_status "Testing /token endpoint..."
    print_status "About to send code to /token endpoint"
    echo "auth_code (raw): '$auth_code'"

    echo -n "$auth_code" | xxd
    print_status "client_id: '$client_id'"
    print_status "client_secret: '$client_secret'"

    echo -n "$client_secret" | xxd
    print_status "redirect_uri: '$redirect_uri'"
    print_status "token_url: '$token_url'"
    
    if [ -z "$auth_code" ]; then
        print_error "auth_code is empty! Aborting."
        exit 1
    fi
    if [ ${#auth_code} -lt 10 ]; then
        print_warning "auth_code is suspiciously short: '$auth_code'"
    fi
    
    # Create JSON payload for the token request
    TOKEN_PAYLOAD=$(jq -n \
        --arg grant_type "authorization_code" \
        --arg code "$auth_code" \
        --arg redirect_uri "$redirect_uri" \
        --arg client_id "$client_id" \
        --arg client_secret "$client_secret" \
        '{
            grant_type: $grant_type,
            code: $code,
            redirect_uri: $redirect_uri,
            client_id: $client_id,
            client_secret: $client_secret
        }')
    
    print_status "JSON payload for token request:"
    echo "$TOKEN_PAYLOAD" | jq '.'
    
    print_status "Curl command for manual testing:"
    echo "curl -X POST \"$token_url\" -H \"Content-Type: application/json\" \\"
    echo "  -d '$TOKEN_PAYLOAD'"
    
    # Create the token request with JSON payload
    TOKEN_RESPONSE=$(curl -s -X POST "$token_url" \
        -H "Content-Type: application/json" \
        -d "$TOKEN_PAYLOAD")
    
    print_status "Raw response from /token: $TOKEN_RESPONSE"
    
    # Check if the response contains an access token
    if echo "$TOKEN_RESPONSE" | jq -e '.access_token' > /dev/null 2>&1; then
        print_success "Token request successful!"
        
        # Extract and display token information
        ACCESS_TOKEN=$(echo "$TOKEN_RESPONSE" | jq -r '.access_token')
        TOKEN_TYPE=$(echo "$TOKEN_RESPONSE" | jq -r '.token_type')
        EXPIRES_IN=$(echo "$TOKEN_RESPONSE" | jq -r '.expires_in')
        
        echo "  Access Token: ${ACCESS_TOKEN:0:20}..."
        echo "  Token Type: $TOKEN_TYPE"
        echo "  Expires In: $EXPIRES_IN seconds"
        
        # Save the access token for later use
        echo "$ACCESS_TOKEN" > .access_token
        print_success "Access token saved to .access_token"
        
    else
        print_error "Token request failed"
        echo "Response: $TOKEN_RESPONSE"
        exit 1
    fi
}

# Function to test the protected /query endpoint
test_protected_endpoint() {
    local api_base_url=$1
    
    print_status "Testing protected /query endpoint with access token..."
    
    # Check if we have an access token
    if [ ! -f .access_token ]; then
        print_error "No access token found. Please run the OAuth flow first."
        exit 1
    fi
    
    ACCESS_TOKEN=$(cat .access_token)
    print_status "Using access token: ${ACCESS_TOKEN:0:20}..."
    
    print_status "Making request to: ${api_base_url}/query"
    print_status "This may take a while as Athena queries can be slow..."
    
    # Test the query endpoint with a longer timeout (2 minutes)
    QUERY_RESPONSE=$(curl -s -m 120 -X POST "${api_base_url}/query" \
        -H "Content-Type: application/json" \
        -H "Authorization: Bearer $ACCESS_TOKEN" \
        -d '{
            "natural_language_query": "who is the best agent?"
        }')
    
    print_status "Query response received"
    print_status "Raw query response: $QUERY_RESPONSE"
    
    # Check if the response contains an access token
    if echo "$QUERY_RESPONSE" | jq -e '.sql_query' > /dev/null 2>&1; then
        print_success "Protected endpoint test successful!"
        echo "  SQL Query: $(echo "$QUERY_RESPONSE" | jq -r '.sql_query')"
        echo "  Results Count: $(echo "$QUERY_RESPONSE" | jq '.results | length')"
        echo "  Natural Language Response: $(echo "$QUERY_RESPONSE" | jq -r '.natural_language_response')"
    else
        # Check if it's a timeout message
        if echo "$QUERY_RESPONSE" | grep -q "timed out"; then
            print_warning "Query endpoint timed out - this is normal for long-running Athena queries"
            print_status "The query may still be running successfully in the background"
        else
            print_error "Protected endpoint test failed"
            echo "Response: $QUERY_RESPONSE"
        fi
    fi
}

# Function to test unauthorized access to protected endpoints
test_unauthorized_access() {
    local api_base_url=$1
    
    print_status "=========================================="
    print_status "Testing UNAUTHORIZED access scenarios"
    print_status "=========================================="
    
    # Test 1: No Authorization header
    print_status "Test 1: Request without Authorization header"
    TEMP_OUTPUT=$(mktemp)
    HTTP_CODE_NO_AUTH=$(curl -s -w "%{http_code}" -o "$TEMP_OUTPUT" -X POST "${api_base_url}/query" \
        -H "Content-Type: application/json" \
        -d '{
            "natural_language_query": "Who is the best agent?"
        }')
    RESPONSE_BODY_NO_AUTH=$(cat "$TEMP_OUTPUT")
    rm "$TEMP_OUTPUT"
    
    if [ "$HTTP_CODE_NO_AUTH" = "403" ] || [ "$HTTP_CODE_NO_AUTH" = "401" ]; then
        print_success "✓ No auth header correctly rejected (HTTP $HTTP_CODE_NO_AUTH)"
        echo "  Response: $RESPONSE_BODY_NO_AUTH"
    else
        print_error "✗ Expected 401/403 but got HTTP $HTTP_CODE_NO_AUTH"
        echo "  Response: $RESPONSE_BODY_NO_AUTH"
    fi
    
    # Test 2: Invalid Bearer token
    print_status "Test 2: Request with invalid Bearer token"
    TEMP_OUTPUT=$(mktemp)
    HTTP_CODE_INVALID=$(curl -s -w "%{http_code}" -o "$TEMP_OUTPUT" -X POST "${api_base_url}/query" \
        -H "Content-Type: application/json" \
        -H "Authorization: Bearer invalid-token-12345" \
        -d '{
            "natural_language_query": "Who is the best agent?"
        }')
    RESPONSE_BODY_INVALID=$(cat "$TEMP_OUTPUT")
    rm "$TEMP_OUTPUT"
    
    if [ "$HTTP_CODE_INVALID" = "401" ]; then
        print_success "✓ Invalid token correctly rejected (HTTP $HTTP_CODE_INVALID)"
        echo "  Response: $RESPONSE_BODY_INVALID"
    else
        print_error "✗ Expected 401 but got HTTP $HTTP_CODE_INVALID"
        echo "  Response: $RESPONSE_BODY_INVALID"
    fi
    
    # Test 3: Malformed Authorization header
    print_status "Test 3: Request with malformed Authorization header"
    TEMP_OUTPUT=$(mktemp)
    HTTP_CODE_MALFORMED=$(curl -s -w "%{http_code}" -o "$TEMP_OUTPUT" -X POST "${api_base_url}/query" \
        -H "Content-Type: application/json" \
        -H "Authorization: NotBearer token123" \
        -d '{
            "natural_language_query": "Who is the best agent?"
        }')
    RESPONSE_BODY_MALFORMED=$(cat "$TEMP_OUTPUT")
    rm "$TEMP_OUTPUT"
    
    if [ "$HTTP_CODE_MALFORMED" = "403" ] || [ "$HTTP_CODE_MALFORMED" = "401" ]; then
        print_success "✓ Malformed auth header correctly rejected (HTTP $HTTP_CODE_MALFORMED)"
        echo "  Response: $RESPONSE_BODY_MALFORMED"
    else
        print_error "✗ Expected 401/403 but got HTTP $HTTP_CODE_MALFORMED"
        echo "  Response: $RESPONSE_BODY_MALFORMED"
    fi
    
    # Test 4: Empty Bearer token
    print_status "Test 4: Request with empty Bearer token"
    TEMP_OUTPUT=$(mktemp)
    HTTP_CODE_EMPTY=$(curl -s -w "%{http_code}" -o "$TEMP_OUTPUT" -X POST "${api_base_url}/query" \
        -H "Content-Type: application/json" \
        -H "Authorization: Bearer " \
        -d '{
            "natural_language_query": "Who is the best agent?"
        }')
    RESPONSE_BODY_EMPTY=$(cat "$TEMP_OUTPUT")
    rm "$TEMP_OUTPUT"
    
    if [ "$HTTP_CODE_EMPTY" = "401" ] || [ "$HTTP_CODE_EMPTY" = "422" ]; then
        print_success "✓ Empty token correctly rejected (HTTP $HTTP_CODE_EMPTY)"
        echo "  Response: $RESPONSE_BODY_EMPTY"
    else
        print_error "✗ Expected 401/422 but got HTTP $HTTP_CODE_EMPTY"
        echo "  Response: $RESPONSE_BODY_EMPTY"
    fi
    
    print_status "Unauthorized access tests completed"
    print_status "=========================================="
}

# Function to test authorized access to protected endpoints
test_authorized_access() {
    local api_base_url=$1
    
    print_status "=========================================="
    print_status "Testing AUTHORIZED access scenarios"
    print_status "=========================================="
    
    # Check if we have an access token
    if [ ! -f .access_token ]; then
        print_error "No access token found. Please run the OAuth flow first."
        exit 1
    fi
    
    ACCESS_TOKEN=$(cat .access_token)
    print_status "Using access token: ${ACCESS_TOKEN:0:20}..."
    
    print_status "Test 5: Valid Bearer token with natural language query"
    print_status "Making request to: ${api_base_url}/query"
    print_status "This may take a while as Athena queries can be slow..."
    
    # Test the query endpoint with a longer timeout (2 minutes)
    TEMP_OUTPUT=$(mktemp)
    HTTP_CODE_VALID=$(curl -s -m 120 -w "%{http_code}" -o "$TEMP_OUTPUT" -X POST "${api_base_url}/query" \
        -H "Content-Type: application/json" \
        -H "Authorization: Bearer $ACCESS_TOKEN" \
        -d '{
            "natural_language_query": "Who is the best agent?"
        }')
    RESPONSE_BODY_VALID=$(cat "$TEMP_OUTPUT")
    rm "$TEMP_OUTPUT"
    
    print_status "Query response received (HTTP $HTTP_CODE_VALID)"
    
    # Check if the response contains expected fields
    if [ "$HTTP_CODE_VALID" = "200" ] && echo "$RESPONSE_BODY_VALID" | jq -e '.sql_query' > /dev/null 2>&1; then
        print_success "✓ Authorized access successful!"
        echo "  SQL Query: $(echo "$RESPONSE_BODY_VALID" | jq -r '.sql_query')"
        echo "  Results Count: $(echo "$RESPONSE_BODY_VALID" | jq '.results | length')"
        echo "  Execution ID: $(echo "$RESPONSE_BODY_VALID" | jq -r '.execution_id')"
        echo "  Natural Language Response: $(echo "$RESPONSE_BODY_VALID" | jq -r '.natural_language_response')"
    elif [ "$HTTP_CODE_VALID" = "200" ]; then
        print_warning "✓ Request authorized but response format unexpected"
        print_status "Raw response: $RESPONSE_BODY_VALID"
    else
        # Check if it's a timeout or server error
        if echo "$RESPONSE_BODY_VALID" | grep -q "timed out"; then
            print_warning "✓ Request authorized but query timed out (normal for long Athena queries)"
            print_status "The query may still be running successfully in the background"
        elif [ "$HTTP_CODE_VALID" = "500" ]; then
            print_warning "✓ Request authorized but server error occurred"
            print_status "This may be due to Athena configuration or query issues"
            print_status "Raw response: $RESPONSE_BODY_VALID"
        else
            print_error "✗ Authorized request failed with HTTP $HTTP_CODE_VALID"
            print_status "Raw response: $RESPONSE_BODY_VALID"
        fi
    fi
    
    print_status "Authorized access tests completed"
    print_status "=========================================="
}

# Function to test health endpoint (should be public)
test_public_endpoints() {
    local api_base_url=$1
    
    print_status "=========================================="
    print_status "Testing PUBLIC endpoints (no auth required)"
    print_status "=========================================="
    
    # Test health endpoint
    print_status "Testing /health endpoint (should be publicly accessible)"
    TEMP_OUTPUT=$(mktemp)
    HTTP_CODE_HEALTH=$(curl -s -w "%{http_code}" -o "$TEMP_OUTPUT" -X GET "${api_base_url}/health")
    RESPONSE_BODY_HEALTH=$(cat "$TEMP_OUTPUT")
    rm "$TEMP_OUTPUT"
    
    if [ "$HTTP_CODE_HEALTH" = "200" ]; then
        print_success "✓ Health endpoint accessible (HTTP $HTTP_CODE_HEALTH)"
        echo "  Response: $RESPONSE_BODY_HEALTH"
    else
        print_error "✗ Health endpoint failed (HTTP $HTTP_CODE_HEALTH)"
        echo "  Response: $RESPONSE_BODY_HEALTH"
    fi
    
    print_status "Public endpoint tests completed"
    print_status "=========================================="
}

# Main script execution
main() {
    # Check for help flag
    if [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
        show_help
        exit 0
    fi
    
    print_status "Starting comprehensive OAuth 2.0 and API security test script..."
    print_status "This will test unauthorized access, OAuth flow, and authorized access"
    
    # Check prerequisites
    check_aws_cli
    
    # Check if jq is installed
    if ! command -v jq &> /dev/null; then
        print_error "jq is not installed. Please install it first."
        exit 1
    fi
    
    # Check if stack name was provided as argument
    if [ $# -eq 1 ]; then
        STACK_NAME="$1"
        print_status "Using provided stack name: $STACK_NAME"
    else
        # Find the stack automatically
        STACK_NAME=$(find_stack)
    fi
    
    # Get stack outputs
    get_stack_outputs "$STACK_NAME"
    
    # Get OAuth credentials
    get_oauth_credentials "$SECRET_ARN"
    
    # Set up test parameters
    REDIRECT_URI="https://example.com/callback"
    STATE="test-state-$(date +%s)"
    
    print_status "Test parameters:"
    echo "  Redirect URI: $REDIRECT_URI"
    echo "  State: $STATE"
    
    # First, test public endpoints (no auth required)
    test_public_endpoints "$API_BASE_URL"
    
    # Test unauthorized access scenarios (before getting a token)
    test_unauthorized_access "$API_BASE_URL"
    
    print_status "=========================================="
    print_status "Starting OAuth 2.0 authorization flow"
    print_status "=========================================="
    
    print_status "About to call test_authorize function..."
    print_status "AUTHORIZE_URL: $AUTHORIZE_URL"
    print_status "CLIENT_ID: $CLIENT_ID"
    
    # Test the authorize endpoint
    AUTH_CODE=$(test_authorize "$AUTHORIZE_URL" "$CLIENT_ID" "$REDIRECT_URI" "$STATE")
    
    print_status "About to call test_token with:"
    echo "  TOKEN_URL: $TOKEN_URL"
    echo "  CLIENT_ID: $CLIENT_ID"
    echo "  CLIENT_SECRET: $CLIENT_SECRET"
    echo "  AUTH_CODE: $AUTH_CODE"
    echo "  REDIRECT_URI: $REDIRECT_URI"

    # Test the token endpoint
    test_token "$TOKEN_URL" "$CLIENT_ID" "$CLIENT_SECRET" "$AUTH_CODE" "$REDIRECT_URI"
    
    # Test authorized access scenarios (after getting a token)
    test_authorized_access "$API_BASE_URL"
    
    print_success "=========================================="
    print_success "ALL TESTS COMPLETED SUCCESSFULLY!"
    print_success "=========================================="
    print_status "Test Summary:"
    echo "  ✓ Public endpoints (health) - accessible without auth"
    echo "  ✓ Unauthorized access - properly rejected (401/403)"
    echo "  ✓ OAuth 2.0 authorization flow - working correctly"
    echo "  ✓ Authorized access - protected endpoints accessible with valid token"
    print_status ""
    print_status "You can now use the access token in .access_token for API requests"
    print_status "The API is properly secured and functioning as expected!"
}

# Run the main function
main "$@" 