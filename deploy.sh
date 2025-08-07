#!/bin/bash

# Deploy script for Natural Language to SQL API

# Exit immediately if any command fails
set -e

# Exit immediately if any variable is unset
set -u

echo "🚀 Deploying Natural Language to SQL API..."

# Load environment variables from .env file if it exists
if [ -f ".env" ]; then
    echo "📄 Loading environment variables from .env file..."
    export $(grep -v '^#' .env | xargs)
    echo "✅ .env file loaded"
else
    echo "⚠️ No .env file found. Using environment variables directly."
fi

# Check for required environment variables
if [ -z "$ATHENA_DATABASE" ]; then
    echo "❌ ATHENA_DATABASE environment variable is required"
    echo "Example: ATHENA_DATABASE=my-database ./deploy.sh"
    exit 1
fi

if [ -z "$ATHENA_OUTPUT_LOCATION" ]; then
    echo "❌ ATHENA_OUTPUT_LOCATION environment variable is required"
    echo "Example: ATHENA_OUTPUT_LOCATION=s3://my-bucket/path ./deploy.sh"
    exit 1
fi

if [ -z "$BEDROCK_MODEL_ID" ]; then
    echo "❌ BEDROCK_MODEL_ID environment variable is required"
    echo "Example: BEDROCK_MODEL_ID=us.amazon.nova-pro-v1:0 ./deploy.sh"
    exit 1
fi

if [ -z "$AWS_REGION" ]; then
    echo "⚠️ AWS_REGION not set, defaulting to us-west-2"
    export AWS_REGION="us-west-2"
fi

if [ -z "$AMAZON_Q_WEB_URI" ]; then
    echo "❌ AMAZON_Q_WEB_URI environment variable is required"
    echo "Example: AMAZON_Q_WEB_URI=https://your-q-app.chat.qbusiness.us-west-2.on.aws ./deploy.sh"
    exit 1
fi

echo "📋 Configuration:"
echo "  - ATHENA_DATABASE: $ATHENA_DATABASE"
echo "  - ATHENA_OUTPUT_LOCATION: $ATHENA_OUTPUT_LOCATION"
echo "  - BEDROCK_MODEL_ID: $BEDROCK_MODEL_ID"
echo "  - AWS_REGION: $AWS_REGION"
echo "  - AMAZON_Q_WEB_URI: $AMAZON_Q_WEB_URI"

# Check if CDK CLI is installed
if ! command -v cdk &> /dev/null; then
    echo "❌ CDK CLI not found. Installing..."
    npm install -g aws-cdk
fi

# Install CDK dependencies
echo "📦 Installing CDK dependencies..."
pip3 install -r requirements-cdk.txt --upgrade

# Alternative installation if first attempt fails
if ! python3 -c "import aws_cdk" 2>/dev/null; then
    echo "🔄 Retrying CDK installation with different approach..."
    pip3 install aws-cdk-lib==2.100.0 constructs --upgrade --force-reinstall
fi

# Verify CDK installation
echo "🔍 Verifying CDK installation..."
python3 -c "import aws_cdk as cdk; print('✅ CDK installed successfully')" || {
    echo "❌ CDK Python library not properly installed"
    echo "💡 Try manually running: pip3 install aws-cdk-lib constructs"
    exit 1
}

# Clean up any existing packages in lambda directory
echo "🧹 Cleaning up existing packages..."
cd lambda

# Remove existing packages more thoroughly
echo "Removing existing Python packages..."
rm -rf fastapi* pydantic* starlette* mangum* boto3* botocore* urllib3* certifi* 2>/dev/null || true
rm -rf typing_extensions* six* dateutil* jmespath* s3transfer* 2>/dev/null || true
find . -name "*.dist-info" -type d -exec rm -rf {} + 2>/dev/null || true
find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

# Install Lambda dependencies
echo "📦 Installing Lambda dependencies..."
if command -v docker &> /dev/null; then
    echo "Using Docker to install packages for Lambda (Amazon Linux)..."
    docker run --rm --platform linux/amd64 -v "$PWD":/var/task -w /var/task python:slim-bookworm \
        /bin/bash -c "pip install -r requirements.txt -t . --no-cache-dir --upgrade"
else
    echo "Docker not found. Installing packages locally..."
    pip3 install -r requirements.txt -t . --no-cache-dir --upgrade
fi

# Verify key packages are installed
echo "🔍 Verifying Lambda packages installation..."
MISSING_PACKAGES=()

if [ -d "fastapi" ] || [ -f "fastapi.py" ]; then
    echo "✅ FastAPI installed"
else
    echo "❌ FastAPI not found"
    MISSING_PACKAGES+=("fastapi")
fi

if [ -d "pydantic" ] || [ -f "pydantic.py" ]; then
    echo "✅ Pydantic installed"
else
    echo "❌ Pydantic not found"
    MISSING_PACKAGES+=("pydantic")
fi

if [ -d "mangum" ] || [ -f "mangum.py" ]; then
    echo "✅ Mangum installed"
else
    echo "❌ Mangum not found"
    MISSING_PACKAGES+=("mangum")
fi

if [ ${#MISSING_PACKAGES[@]} -gt 0 ]; then
    echo "❌ Missing packages: ${MISSING_PACKAGES[*]}"
    echo "🔄 Attempting manual installation..."
    pip3 install fastapi==0.104.1 pydantic==1.10.13 mangum==0.17.0 boto3==1.34.0 -t . --no-cache-dir --force-reinstall
    
    # Check again
    if [ ! -d "fastapi" ] && [ ! -f "fastapi.py" ]; then
        echo "❌ FastAPI installation failed. Please install manually:"
        echo "cd lambda && pip3 install -r requirements.txt -t ."
        exit 1
    fi
fi

echo "✅ All Lambda dependencies installed successfully"
cd ..

# Bootstrap CDK (only needed once per account/region)
echo "🔧 Bootstrapping CDK..."
if ! cdk bootstrap; then
    echo "❌ CDK bootstrap failed!"
    exit 1
fi

# Deploy the stack with environment variables
echo "🚀 Deploying stack..."
if ! cdk deploy \
  --require-approval never \
  --context athenaDatabase="$ATHENA_DATABASE" \
  --context athenaOutputLocation="$ATHENA_OUTPUT_LOCATION" \
  --context bedrockModelId="$BEDROCK_MODEL_ID" \
  --context awsRegion="$AWS_REGION" \
  --context amazonQWebUri="$AMAZON_Q_WEB_URI"; then
    echo "❌ CDK deployment failed!"
    exit 1
fi

echo "✅ Deployment complete!"
echo ""
echo "📋 Stack outputs will show:"
echo "  - API Gateway URL"
echo "  - OpenAPI Spec URL"
echo "  - Swagger UI URL"
echo "  - ReDoc URL"
echo "  - Health Check URL"
echo "  - Query Endpoint URL"
echo "  - OAuth Client ID (persistent across deployments)"
echo ""
echo "🔐 OAuth Credentials:"
echo "  - OAuth client credentials are preserved across stack updates"
echo "  - If this is the first deployment, new credentials were generated"
echo "  - If updating an existing stack, your existing credentials remain unchanged"
echo "  - Credentials are stored securely in AWS Secrets Manager"