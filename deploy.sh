#!/usr/bin/env bash
set -euo pipefail

# This script packages the Lambda function and deploys it with a public Function URL.
# Requirements: awscli v2, python3, pip

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"

# Configurable via env vars
: "${FUNCTION_NAME:=xls-webhook-processor}"
: "${ROLE_NAME:=xls-webhook-processor-role}"
: "${RUNTIME:=python3.11}"
: "${ARCH:=arm64}"
: "${TIMEOUT:=60}"
: "${MEMORY:=512}"
: "${REGION:=${AWS_DEFAULT_REGION:-us-east-1}}"

BUILD_DIR="${ROOT_DIR}/build_lambda"
ZIP_FILE="${ROOT_DIR}/function.zip"

echo "[1/6] Preparing build directory..."
rm -rf "$BUILD_DIR" "$ZIP_FILE"
mkdir -p "$BUILD_DIR"

echo "[2/6] Installing dependencies into build dir..."
python3 -m pip install --upgrade pip >/dev/null
python3 -m pip install -r requirements.txt -t "$BUILD_DIR" >/dev/null

echo "[3/6] Copying function code..."
cp "${ROOT_DIR}/lambda_function.py" "$BUILD_DIR/"
cp "${ROOT_DIR}/process_xls.py" "$BUILD_DIR/"

echo "[4/6] Zipping package..."
cd "$BUILD_DIR"
zip -rq "$ZIP_FILE" .
cd "$ROOT_DIR"

aws_cmd() {
  aws --region "$REGION" "$@"
}

ensure_role() {
  set +e
  aws_cmd iam get-role --role-name "$ROLE_NAME" >/dev/null 2>&1
  local has_role=$?
  set -e
  if [ $has_role -ne 0 ]; then
    echo "Creating IAM role $ROLE_NAME..."
    TRUST_POLICY='{
      "Version": "2012-10-17",
      "Statement": [
        {
          "Effect": "Allow",
          "Principal": {"Service": "lambda.amazonaws.com"},
          "Action": "sts:AssumeRole"
        }
      ]
    }'
    aws_cmd iam create-role --role-name "$ROLE_NAME" --assume-role-policy-document "$TRUST_POLICY" >/dev/null
    aws_cmd iam attach-role-policy --role-name "$ROLE_NAME" --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole >/dev/null
    aws_cmd iam attach-role-policy --role-name "$ROLE_NAME" --policy-arn arn:aws:iam::aws:policy/AmazonS3ReadOnlyAccess >/dev/null
    echo "Waiting for role to propagate..."
    sleep 10
  else
    echo "Using existing IAM role $ROLE_NAME"
  fi
}

create_or_update_function() {
  set +e
  aws_cmd lambda get-function --function-name "$FUNCTION_NAME" >/dev/null 2>&1
  local exists=$?
  set -e
  ROLE_ARN=$(aws_cmd iam get-role --role-name "$ROLE_NAME" --query 'Role.Arn' --output text)
  if [ $exists -ne 0 ]; then
    echo "Creating Lambda function $FUNCTION_NAME..."
    aws_cmd lambda create-function \
      --function-name "$FUNCTION_NAME" \
      --runtime "$RUNTIME" \
      --role "$ROLE_ARN" \
      --handler lambda_function.handler \
      --architectures "$ARCH" \
      --timeout "$TIMEOUT" \
      --memory-size "$MEMORY" \
      --zip-file "fileb://$ZIP_FILE" >/dev/null
  else
    echo "Updating code for $FUNCTION_NAME..."
    aws_cmd lambda update-function-code \
      --function-name "$FUNCTION_NAME" \
      --zip-file "fileb://$ZIP_FILE" >/dev/null
  fi
}

ensure_function_url() {
  set +e
  URL=$(aws_cmd lambda get-function-url-config --function-name "$FUNCTION_NAME" --query 'FunctionUrl' --output text 2>/dev/null)
  local has_url=$?
  set -e
  if [ $has_url -ne 0 ]; then
    echo "Creating Function URL (public)..."
    URL=$(aws_cmd lambda create-function-url-config --function-name "$FUNCTION_NAME" --auth-type NONE --query 'FunctionUrl' --output text)
    set +e
    aws_cmd lambda add-permission \
      --function-name "$FUNCTION_NAME" \
      --statement-id FunctionURLAllowPublic \
      --action lambda:InvokeFunctionUrl \
      --principal "*" >/dev/null 2>&1 || true
    set -e
  fi
  echo "$URL"
}

echo "[5/6] Ensuring IAM role..."
ensure_role
echo "[6/6] Creating/Updating Lambda function..."
create_or_update_function

URL=$(ensure_function_url)
echo ""
echo "Deployed successfully!"
echo "Function URL: $URL"
echo ""
echo "Invoke example (HTTP GET):"
echo "$URL?source=<http-or-s3-url>&sheet=<optional-sheet-name>"
echo ""
echo "Invoke example (HTTP POST JSON):"
cat <<EOF
{
  "source": "https://example.com/data.xlsx",
  "sheet": "Hoja1",
  "max_cols": 20,
  "limit_rows": 100,
  "keep_empty_rows": false,
  "meta": true
}
EOF


