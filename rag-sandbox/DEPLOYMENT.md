# Deployment Guide — RAG Pipeline on Azure

This guide explains how to deploy the full RAG pipeline infrastructure from an **empty resource group** using Azure Bicep. The deployment requires only **Contributor** permissions — no Owner or role assignment capability is needed.

---

## Prerequisites

Install the following tools before you begin:

```bash
# Azure CLI (v2.50+)
brew install azure-cli        # macOS
# or: https://learn.microsoft.com/cli/azure/install-azure-cli

# Azure Bicep (included in Azure CLI 2.20+, but upgrade to be safe)
az bicep install && az bicep upgrade

# Azure Functions Core Tools v4 (for code deployment)
brew install azure-functions-core-tools@4

# Verify all tools
az --version
az bicep version
func --version
python3 --version   # 3.9+ required
```

---

## Step 1 — Login and select subscription

```bash
az login

# List available subscriptions
az account list --output table

# Set the one you want to deploy into
az account set --subscription "<your-subscription-id>"
```

---

## Step 2 — Create the Resource Group

The Bicep files assume an **empty resource group** exists. Create it first:

```bash
az group create \
  --name rag-sandbox-rg \
  --location uksouth
```

You need **Contributor** on this resource group (or at subscription level).

---

## Step 3 — Prepare the parameters file

Copy the example file and fill in your deployer Object ID:

```bash
cd rag-sandbox/infra

cp main.parameters.example.json main.parameters.json
```

Get your Object ID:

```bash
az ad signed-in-user show --query id -o tsv
```

Edit `main.parameters.json` and replace `YOUR_OBJECT_ID_HERE` with the output of the command above:

```json
{
  "parameters": {
    "location":             { "value": "uksouth" },
    "environmentName":      { "value": "sandbox" },
    "openAiEmbeddingModel": { "value": "text-embedding-3-small" },
    "openAiChatModel":      { "value": "gpt-4o" },
    "computeLocation":      { "value": "canadacentral" },
    "deployerObjectId":     { "value": "<paste-your-object-id-here>" }
  }
}
```

> **Why is `deployerObjectId` needed?**  
> The Bicep deployment writes API keys into Key Vault as secrets. To do that, the deploying user needs Key Vault secret management permissions. Since we can't do role assignments (Contributor restriction), we use a Key Vault **access policy** instead — and the policy needs your Object ID to identify who you are.

---

## Step 4 — Deploy the infrastructure

Run the Bicep deployment. This takes **8–12 minutes** because it provisions OpenAI model deployments which are slow.

```bash
cd rag-sandbox/infra

DEPLOYMENT_OUTPUT=$(az deployment group create \
  --resource-group rag-sandbox-rg \
  --template-file main.bicep \
  --parameters main.parameters.json \
  --query properties.outputs \
  --output json)

echo "$DEPLOYMENT_OUTPUT" | python3 -m json.tool
```

Save the outputs — you will need them in later steps:

```bash
FUNCTION_APP_NAME=$(echo "$DEPLOYMENT_OUTPUT" | python3 -c "import sys,json; print(json.load(sys.stdin)['functionAppName']['value'])")
FUNCTION_APP_URL=$(echo "$DEPLOYMENT_OUTPUT"  | python3 -c "import sys,json; print(json.load(sys.stdin)['functionAppUrl']['value'])")
APP_SERVICE_URL=$(echo "$DEPLOYMENT_OUTPUT"   | python3 -c "import sys,json; print(json.load(sys.stdin)['appServiceUrl']['value'])")
STORAGE_ACCOUNT=$(echo "$DEPLOYMENT_OUTPUT"   | python3 -c "import sys,json; print(json.load(sys.stdin)['storageAccountName']['value'])")
KV_NAME=$(echo "$DEPLOYMENT_OUTPUT"           | python3 -c "import sys,json; print(json.load(sys.stdin)['keyVaultName']['value'])")

echo "Function App : $FUNCTION_APP_NAME"
echo "Function URL : $FUNCTION_APP_URL"
echo "Chat API URL : $APP_SERVICE_URL"
echo "Storage      : $STORAGE_ACCOUNT"
echo "Key Vault    : $KV_NAME"
```

### What the Bicep deployment creates (in order)

| Layer | Resources created | Why |
|---|---|---|
| **1 — Shared services** | Log Analytics, App Insights, Storage Account + containers, Azure OpenAI + model deployments, AI Search, Key Vault | Foundation services; deployed in parallel |
| **2 — Secrets** | 3 Key Vault secrets: `openai-api-key`, `search-api-key`, `storage-connection-string` | Retrieved from services via `listKeys`/`listAdminKeys` and stored securely |
| **3 — Compute** | Function App + plan, App Service + plan | Apps configured with `@Microsoft.KeyVault(...)` references in settings |
| **4 — Access** | Key Vault access policies for both app managed identities | Grants `get`+`list` on secrets so apps can resolve their KV references at runtime |

---

## Step 5 — Deploy the Function App code

```bash
cd rag-sandbox/functions

func azure functionapp publish "$FUNCTION_APP_NAME" --python
```

This uses Oryx remote build — takes ~3 minutes while it installs Python dependencies on the server.

---

## Step 6 — Deploy the Chat API code

```bash
cd rag-sandbox/api

zip -r /tmp/api.zip . -x "*.pyc" "__pycache__/*" ".venv/*" "Dockerfile"

CREDS=$(az webapp deployment list-publishing-credentials \
  --name "${APP_SERVICE_URL##https://}" \
  --resource-group rag-sandbox-rg \
  --query "{user:publishingUserName,pass:publishingPassword}" -o json 2>/dev/null || \
  az webapp deployment list-publishing-credentials \
  --resource-group rag-sandbox-rg \
  --ids "$(az webapp list --resource-group rag-sandbox-rg --query "[?contains(name,'rag-api')].id" -o tsv)" \
  --query "{user:publishingUserName,pass:publishingPassword}" -o json)

API_USER=$(echo $CREDS | python3 -c "import sys,json; print(json.load(sys.stdin)['user'])")
API_PASS=$(echo $CREDS | python3 -c "import sys,json; print(json.load(sys.stdin)['pass'])")
API_NAME=$(az webapp list --resource-group rag-sandbox-rg --query "[?contains(name,'rag-api')].name" -o tsv)

curl -s -w "\nHTTP:%{http_code}" -X POST \
  "https://${API_NAME}.scm.azurewebsites.net/api/zipdeploy" \
  -u "${API_USER}:${API_PASS}" \
  -H "Content-Type: application/octet-stream" \
  --data-binary @/tmp/api.zip
```

Expected output: `HTTP:200`

---

## Step 7 — Upload a document and run the pipeline

### Get the Function App key

```bash
FUNC_KEY=$(az functionapp keys list \
  --name "$FUNCTION_APP_NAME" \
  --resource-group rag-sandbox-rg \
  --query "functionKeys.default" -o tsv)
```

### Upload a document

```bash
STORAGE_KEY=$(az storage account keys list \
  --account-name "$STORAGE_ACCOUNT" \
  --resource-group rag-sandbox-rg \
  --query "[0].value" -o tsv)

az storage blob upload \
  --account-name "$STORAGE_ACCOUNT" \
  --container-name input-files \
  --name "my-document.pdf" \
  --file /path/to/my-document.pdf \
  --account-key "$STORAGE_KEY"
```

### Trigger the ingest pipeline (chunk → embed → index)

```bash
curl -s -X POST \
  "${FUNCTION_APP_URL}/api/ingest?code=${FUNC_KEY}" \
  -H "Content-Type: application/json" \
  -d '{"fileName": "my-document.pdf"}'
```

Expected response:
```json
[{"file": "my-document.pdf", "chunks": 44, "status": "ok", "chunksBlob": "raw-files/my-document.pdf.chunks.json"}]
```

### Query the chat API

```bash
curl -s -X POST "${APP_SERVICE_URL}/chat" \
  -H "Content-Type: application/json" \
  -d '{"question": "What is this document about?"}'
```

Or open the Swagger UI in your browser:
```
https://<app-service-name>.azurewebsites.net/docs
```

---

## Verify the deployment

### Check all resources were created

```bash
az resource list --resource-group rag-sandbox-rg --output table
```

### Verify Key Vault secrets exist

```bash
az keyvault secret list --vault-name "$KV_NAME" --output table
```

### Verify AI Search index after first ingest

```bash
SEARCH_KEY=$(az search admin-key show \
  --service-name $(az search service list --resource-group rag-sandbox-rg --query "[0].name" -o tsv) \
  --resource-group rag-sandbox-rg \
  --query "primaryKey" -o tsv)

SEARCH_ENDPOINT=$(az search service list \
  --resource-group rag-sandbox-rg \
  --query "[0].name" -o tsv | xargs -I{} echo "https://{}.search.windows.net")

curl -s "${SEARCH_ENDPOINT}/indexes?api-version=2024-07-01" \
  -H "api-key: $SEARCH_KEY" | python3 -m json.tool
```

### Check Function App settings resolved from Key Vault

```bash
az functionapp config appsettings list \
  --name "$FUNCTION_APP_NAME" \
  --resource-group rag-sandbox-rg \
  --query "[?name=='OPENAI_API_KEY' || name=='SEARCH_API_KEY' || name=='STORAGE_CONNECTION_STRING'].{name:name,value:value}" \
  --output table
```

Settings should show `@Microsoft.KeyVault(...)` references — the actual values are resolved at runtime and never exposed in plain text.

---

## Tear down

To delete all resources:

```bash
az group delete --name rag-sandbox-rg --yes
```

> **Note:** Key Vault has soft-delete enabled (`softDeleteRetentionInDays: 7`). If you want to immediately recreate the vault with the same name (e.g., re-running the deployment on a new resource group), purge the deleted vault first:
> ```bash
> az keyvault purge --name <vault-name> --location uksouth
> ```

---

## Troubleshooting

### Function App returns 404 after deployment

The app needs a cold start. Wait 30 seconds and retry. If it persists:
```bash
az functionapp restart --name "$FUNCTION_APP_NAME" --resource-group rag-sandbox-rg
```

### `Forbidden` error when calling ingest

Key Vault access policies take 1–2 minutes to propagate. Wait and retry.  
To verify the policy is set:
```bash
az keyvault show --name "$KV_NAME" \
  --query "properties.accessPolicies[].{oid:objectId,perms:permissions.secrets}" \
  --output table
```

### `Operation returned an invalid status 'Forbidden'` on AI Search

The Search service uses API key auth. Confirm the `SEARCH_API_KEY` app setting is set and the Key Vault secret exists:
```bash
az keyvault secret show --vault-name "$KV_NAME" --name "search-api-key" --query "value" -o tsv
```

### App Service returning 503

The app may still be building after code deployment. Check the build log:
```bash
az webapp log deployment show \
  --resource-group rag-sandbox-rg \
  --name "$API_NAME"
```

### OpenAI model capacity errors

If model deployments fail with capacity errors, try a different `computeLocation` or reduce capacity in `main.parameters.json`. You can also deploy to `eastus` or `swedencentral` which tend to have more OpenAI capacity.

---

## Architecture summary

```
[User] ──upload──▶ [Blob Storage: input-files]
                          │
                    [Function App /api/ingest]
                          │ reads file
                          │ chunks text (500 tokens, 50 overlap)
                          │ embeds via Azure OpenAI (text-embedding-3-small)
                          │ writes to AI Search (HNSW vector index)
                          │
[User] ──question──▶ [App Service /chat]
                          │ embeds question
                          │ kNN search → top-5 chunks
                          │ GPT-4o generates answer with context
                          └──answer──▶ [User]

All secrets (API keys, connection strings) live in Key Vault.
Apps read them at runtime via @Microsoft.KeyVault(...) app setting references.
No role assignments needed — Contributor permissions only.
```
