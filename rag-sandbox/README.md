# The ORG — RAG Pipeline on Azure

A Retrieval-Augmented Generation (RAG) pipeline that lets **The ORG** ask questions against its own documents and get answers grounded in that content — not just from LLM training data.

Upload a PDF or Word document, trigger ingestion, and start asking questions via the chat API or the built-in Swagger UI.

---

## How it works

```
┌─────────────┐   upload    ┌──────────────┐   chunk + embed   ┌──────────────────┐
│  Your docs  │ ──────────▶ │ Blob Storage │ ────────────────▶ │ Azure AI Search  │
│ (PDF, DOCX) │             │ input-files  │                   │ (vector index)   │
└─────────────┘             └──────────────┘                   └──────────────────┘
                                                                        │
                                                                   kNN lookup
                                                                        │
┌─────────────┐   question  ┌──────────────┐   context + query ┌──────────────────┐
│    User     │ ──────────▶ │  Chat API    │ ────────────────▶ │  Azure OpenAI    │
│             │ ◀────────── │  (FastAPI)   │ ◀──────────────── │  GPT-4o answer   │
└─────────────┘   answer    └──────────────┘                   └──────────────────┘
```

**Ingest pipeline** (Azure Function App):
1. Download document from `input-files` blob container
2. Extract text (PDF, DOCX, TXT, MD supported)
3. Chunk into ~500-token segments with 50-token overlap
4. Embed each chunk via `text-embedding-3-small` (1536 dimensions)
5. Upload chunks + vectors to Azure AI Search (HNSW index)

**Chat pipeline** (App Service — FastAPI):
1. Embed the user's question using the same model
2. Run a kNN vector search to find the top-5 most relevant chunks
3. Pass chunks as context to GPT-4o
4. Return the grounded answer + source references

---

## Repository layout

```
rag-sandbox/
├── api/                  # FastAPI chat application (App Service)
│   ├── main.py           # Routes: GET /health, POST /chat
│   ├── rag.py            # Embed question → search → GPT-4o answer
│   └── search_client.py  # Vector query against AI Search
├── functions/            # Azure Function App (ingest pipeline)
│   ├── function_app.py   # Routes: POST /api/ingest, GET /api/health
│   ├── blob_client.py    # Blob Storage read/write
│   ├── chunker.py        # Token-aware text splitter (tiktoken)
│   ├── embedder.py       # Azure OpenAI embedding calls
│   ├── indexer.py        # AI Search index management + upload
│   └── health_check.py   # End-to-end infrastructure verification
├── infra/                # Bicep infrastructure-as-code
│   ├── main.bicep        # Orchestrator — all modules + secrets
│   ├── main.parameters.example.json
│   └── modules/          # One file per Azure resource type
├── scripts/              # Helper shell scripts
│   ├── deploy.sh         # Full deploy: infra + code
│   ├── seed_index.sh     # Trigger ingestion for uploaded files
│   └── teardown.sh       # Delete all resources
├── DEPLOYMENT.md         # Step-by-step deployment guide
└── .env.example          # Environment variable reference
```

---

## Quick start

### Prerequisites

```bash
brew install azure-cli azure-functions-core-tools@4
az bicep install && az bicep upgrade
python3 --version   # 3.11+
```

### 1 — Fill in parameters

```bash
cd infra
cp main.parameters.example.json main.parameters.json
```

Edit `main.parameters.json`:

```json
{
  "parameters": {
    "location":         { "value": "uksouth" },
    "computeLocation":  { "value": "canadacentral" },
    "deployerObjectId": { "value": "<az ad signed-in-user show --query id -o tsv>" },
    "chatApiKey":       { "value": "<python3 -c \"import secrets; print(secrets.token_urlsafe(32))\">" }
  }
}
```

### 2 — Deploy infrastructure

```bash
az login
az group create --name rag-sandbox-rg --location uksouth

az deployment group create \
  --resource-group rag-sandbox-rg \
  --template-file infra/main.bicep \
  --parameters infra/main.parameters.json \
  --query properties.outputs
```

Takes **8–12 minutes** (OpenAI model deployments are slow).

### 3 — Deploy application code

```bash
# Function App
FUNC_NAME=$(az deployment group show -g rag-sandbox-rg -n main \
  --query properties.outputs.functionAppName.value -o tsv)
cd functions && func azure functionapp publish "$FUNC_NAME" --python && cd ..

# Chat API (App Service)
API_NAME=$(az deployment group show -g rag-sandbox-rg -n main \
  --query properties.outputs.appServiceUrl.value -o tsv | sed 's|https://||')
cd api && zip -r /tmp/api.zip . -x "*.pyc" "__pycache__/*" ".venv/*"
CREDS=$(az webapp deployment list-publishing-credentials \
  --name "$API_NAME" --resource-group rag-sandbox-rg \
  --query "{u:publishingUserName,p:publishingPassword}" -o json)
curl -s -X POST "https://${API_NAME}.scm.azurewebsites.net/api/zipdeploy" \
  -u "$(echo $CREDS | python3 -c "import sys,json;d=json.load(sys.stdin);print(d['u']+':'+d['p'])")" \
  -H "Content-Type: application/octet-stream" --data-binary @/tmp/api.zip
```

### 4 — Upload a document and ingest it

```bash
STORAGE=$(az deployment group show -g rag-sandbox-rg -n main \
  --query properties.outputs.storageAccountName.value -o tsv)
STORAGE_KEY=$(az storage account keys list --account-name "$STORAGE" \
  --resource-group rag-sandbox-rg --query "[0].value" -o tsv)

az storage blob upload \
  --account-name "$STORAGE" --container-name input-files \
  --name "my-document.pdf" --file /path/to/my-document.pdf \
  --account-key "$STORAGE_KEY"

FUNC_KEY=$(az functionapp keys list --name "$FUNC_NAME" \
  --resource-group rag-sandbox-rg --query "functionKeys.default" -o tsv)

curl -s -X POST \
  "https://${FUNC_NAME}.azurewebsites.net/api/ingest?code=${FUNC_KEY}" \
  -H "Content-Type: application/json" \
  -d '{"fileName": "my-document.pdf"}'
```

### 5 — Ask a question

```bash
CHAT_KEY=$(az keyvault secret show --vault-name "<kv-name>" \
  --name "chat-api-key" --query value -o tsv)

curl -s -X POST "https://${API_NAME}.azurewebsites.net/chat" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: ${CHAT_KEY}" \
  -d '{"question": "What does the document say about X?"}'
```

Or open the interactive Swagger UI in your browser (non-production only):
```
https://<app-service-name>.azurewebsites.net/docs
```

---

## Verify the deployment

Run the built-in infrastructure health check — it tests all 8 components end-to-end and cleans up after itself:

```bash
curl -s "https://${FUNC_NAME}.azurewebsites.net/api/health?code=${FUNC_KEY}" \
  | python3 -m json.tool
```

Expected response:
```json
{
  "overall": "ok",
  "duration_ms": 8200,
  "checks": {
    "blob_read":         { "status": "ok", "detail": "Listed N file(s) in input-files." },
    "blob_write":        { "status": "ok", "detail": "Wrote and deleted probe file." },
    "openai_embed":      { "status": "ok", "detail": "Embedded probe text → 1536-dim vector." },
    "search_write":      { "status": "ok", "detail": "Indexed probe document." },
    "search_read":       { "status": "ok", "detail": "kNN search returned N result(s)." },
    "search_cleanup":    { "status": "ok", "detail": "Deleted probe document." },
    "appservice_health": { "status": "ok", "detail": "GET /health → HTTP 200." },
    "appservice_chat":   { "status": "ok", "detail": "POST /chat → HTTP 200. Got answer." }
  }
}
```

HTTP `200` = all ok · `207` = partial failure · `503` = fully down

---

## Local development

### Function App

```bash
cd functions
cp local.settings.json.example local.settings.json
# Fill in your deployed resource values (connection strings, endpoints, keys)
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
func start
```

### Chat API

```bash
cd api
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example .env
# Fill in .env with your values
uvicorn main:app --reload
```

---

## Security

- **No secrets in code or config.** All API keys (OpenAI, AI Search, Storage) are stored in Azure Key Vault. Apps reference them via `@Microsoft.KeyVault(...)` app settings — the raw values are never visible in the portal.
- **Contributor-only deployment.** No Owner permissions or role assignments required.
- **Chat API is authenticated.** All `/chat` requests require an `X-API-Key` header. Generate the key with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` and store it in Key Vault as `chat-api-key`.
- **Error messages are sanitised.** Internal exception details are logged server-side only and never returned in HTTP responses.

See [DEPLOYMENT.md](DEPLOYMENT.md) for the full step-by-step guide.

---

## Tear down

```bash
az group delete --name rag-sandbox-rg --yes --no-wait
```

> Key Vault remains soft-deleted for **7 days**. To immediately free the name for reuse:
> ```bash
> az keyvault purge --name <kv-name> --location uksouth
> ```

---

## Cost estimate (sandbox)

| Resource | SKU | Est. monthly |
|---|---|---|
| Azure OpenAI | S0 (pay-per-use) | $5–20 |
| Azure AI Search | Basic | ~$75 |
| App Service (chat API) | F1 Free | $0 |
| App Service Plan (functions) | B1 Basic | ~$13 |
| Storage Account | Standard LRS | ~$1 |
| Key Vault + App Insights | Standard | ~$3 |
| **Total** | | **~$95–110/month** |
