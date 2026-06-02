#!/usr/bin/env bash
set -euo pipefail

RESOURCE_GROUP="rag-sandbox-rg"
FILE_NAME="${1:-}"

FUNCTION_APP_NAME=$(az deployment group show \
  -g "$RESOURCE_GROUP" -n main \
  --query properties.outputs.functionAppName.value -o tsv)

FUNC_URL=$(az functionapp function show \
  --resource-group "$RESOURCE_GROUP" \
  --name "$FUNCTION_APP_NAME" \
  --function-name ingest \
  --query invokeUrlTemplate -o tsv)

if [ -n "$FILE_NAME" ]; then
  echo "==> Triggering ingestion for: $FILE_NAME"
  curl -s -X POST "$FUNC_URL" \
    -H "Content-Type: application/json" \
    -d "{\"fileName\": \"$FILE_NAME\"}" | python3 -m json.tool
else
  echo "==> Triggering ingestion for all files in input-files container"
  curl -s -X POST "$FUNC_URL" \
    -H "Content-Type: application/json" \
    -d '{}' | python3 -m json.tool
fi
