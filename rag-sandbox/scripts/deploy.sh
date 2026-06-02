#!/usr/bin/env bash
set -euo pipefail

RESOURCE_GROUP="rag-sandbox-rg"
LOCATION="uksouth"

echo "==> Checking prerequisites"
az --version > /dev/null
func --version > /dev/null
python3 --version > /dev/null
az bicep version > /dev/null

echo "==> Creating resource group (idempotent): $RESOURCE_GROUP"
az group create --name "$RESOURCE_GROUP" --location "$LOCATION"

echo "==> Deploying infrastructure (takes 8-12 minutes)"
DEPLOYMENT_OUTPUT=$(az deployment group create \
  --resource-group "$RESOURCE_GROUP" \
  --template-file "$(dirname "$0")/../infra/main.bicep" \
  --parameters "$(dirname "$0")/../infra/main.parameters.json" \
  --query properties.outputs \
  --output json)

echo "==> Deployment outputs:"
echo "$DEPLOYMENT_OUTPUT" | python3 -m json.tool

FUNCTION_APP_NAME=$(echo "$DEPLOYMENT_OUTPUT" | python3 -c "import sys,json; print(json.load(sys.stdin)['functionAppName']['value'])")
API_APP_NAME=$(echo "$DEPLOYMENT_OUTPUT"      | python3 -c "import sys,json; u=json.load(sys.stdin)['appServiceUrl']['value']; print(u.replace('https://','').rstrip('/'))")
STORAGE_ACCOUNT=$(echo "$DEPLOYMENT_OUTPUT"   | python3 -c "import sys,json; print(json.load(sys.stdin)['storageAccountName']['value'])")

echo "==> Deploying Azure Functions code"
(cd "$(dirname "$0")/../functions" && func azure functionapp publish "$FUNCTION_APP_NAME" --python)

echo "==> Deploying App Service (chat API) code via SCM zipdeploy"
(
  cd "$(dirname "$0")/../api"
  zip -r /tmp/rag-api.zip . -x "*.pyc" "__pycache__/*" ".venv/*" "Dockerfile"

  CREDS=$(az webapp deployment list-publishing-credentials \
    --resource-group "$RESOURCE_GROUP" \
    --name "$API_APP_NAME" \
    --query "{user:publishingUserName,pass:publishingPassword}" -o json)

  API_USER=$(echo "$CREDS" | python3 -c "import sys,json; print(json.load(sys.stdin)['user'])")
  API_PASS=$(echo "$CREDS" | python3 -c "import sys,json; print(json.load(sys.stdin)['pass'])")

  HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST \
    "https://${API_APP_NAME}.scm.azurewebsites.net/api/zipdeploy" \
    -u "${API_USER}:${API_PASS}" \
    -H "Content-Type: application/octet-stream" \
    --data-binary @/tmp/rag-api.zip)

  echo "App Service deploy HTTP status: $HTTP_CODE"
  [ "$HTTP_CODE" = "200" ] || { echo "Deploy failed"; exit 1; }
)

echo ""
echo "==> Deployment complete!"
echo "    Function App : $FUNCTION_APP_NAME"
echo "    Chat API     : https://$API_APP_NAME"
echo "    Storage      : $STORAGE_ACCOUNT"
echo ""
echo "Next: upload files to the 'input-files' container, then run scripts/seed_index.sh"
