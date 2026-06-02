# Azure RAG Pipeline — Infrastructure & Application Spec

> **Purpose:** Build a Python-based Retrieval-Augmented Generation (RAG) pipeline on Azure that reads files from an Azure Blob Storage container, chunks and embeds them, stores vectors in Azure AI Search, and exposes a chat API powered by GPT-4o.
>
> **Audience:** Claude Code (or any developer/agent) building this from scratch.
>
> **Deployment model:** Single Azure Resource Group, all infrastructure defined as code (Bicep), Python application code deployed to Azure Functions and App Service.

---

## 1. Architecture overview

### Ingestion flow
```
Blob Storage (input-files)  →  Azure Functions  →  Chunking  →  Azure OpenAI (embeddings)  →  Azure AI Search
                                      ↓
                              Storage Account (raw-files + chunks for audit)
```

### Query/response flow
```
User  →  App Service (Python chat API)  →  Azure OpenAI (embed query)
                                         →  Azure AI Search (top-k retrieval)
                                         →  Azure OpenAI GPT-4o (generate answer)
                                         →  User
```

### Resource group contents
| Resource | Type | Purpose |
|---|---|---|
| `rag-sandbox-rg` | Resource Group | Logical container for everything below |
| `ragstor<suffix>` | Storage Account | Blob containers: `input-files` (source docs), `raw-files` (audit copy), `chunks`, function state |
| `rag-kv-<suffix>` | Key Vault | Optional secrets store (no required secrets in sandbox when using MI throughout) |
| `rag-openai-<suffix>` | Azure OpenAI | Hosts `text-embedding-3-small` + `gpt-4o` deployments |
| `rag-search-<suffix>` | Azure AI Search | Vector index for chunks |
| `rag-func-<suffix>` | Function App | Ingestion pipeline (Blob Storage → embed → index) |
| `rag-api-<suffix>` | App Service | Python chat API (FastAPI) |
| `rag-plan-<suffix>` | App Service Plan | Hosts the App Service (Linux B1) |
| `rag-appi-<suffix>` | Application Insights | Logs and telemetry for both apps |
| `rag-law-<suffix>` | Log Analytics Workspace | Backs Application Insights |

> `<suffix>` is a short unique string (e.g. 4-char hash of subscription ID) appended to globally-unique names. The Bicep template generates this automatically.

---

## 2. Prerequisites

### Tooling (local machine)
- **Azure CLI** v2.55+ — `az --version`
- **Bicep CLI** — installed automatically by Azure CLI on first use, or `az bicep install`
- **Python** 3.11+ — `python --version`
- **Azure Functions Core Tools** v4 — `func --version`
- **Git** — for version control
- An IDE (VS Code recommended, with Azure + Bicep extensions)

### Azure prerequisites
- An **Azure subscription** with permissions to:
  - Create resource groups
  - Create resources of all types listed above
  - Create role assignments (i.e. `Owner` or `User Access Administrator` + `Contributor`)
- **Quota for Azure OpenAI** in your chosen region. Azure OpenAI requires a separate access request in some tenants — check the Azure portal under *Azure OpenAI → Create*. If quota is blocked, raise a support request before proceeding.

> No Microsoft 365 tenant or App Registration is required. All authentication is handled by Azure Managed Identities.

### Recommended region
**UK South** or **East US 2** — both have full availability for Azure OpenAI (`gpt-4o` and `text-embedding-3-small`) and Azure AI Search vector features. Confirm current availability at <https://learn.microsoft.com/azure/ai-services/openai/concepts/models>.

---

## 3. Identity & access — the accounts you'll need

There are **two distinct identities** at play. Set them up in this order.

### 3.1 Your user account (the developer/admin)
- The Entra ID (Azure AD) user you sign into the Azure CLI with: `az login`
- Needs **Owner** or **Contributor + User Access Administrator** on the subscription (or at minimum on the resource group once created)
- Used for: deploying infrastructure, assigning roles, uploading source files, viewing logs

### 3.2 System-assigned Managed Identities — for Azure-to-Azure auth
**These are created automatically by Bicep.** No manual setup needed. They allow the Function App and App Service to authenticate to Azure resources (Storage, AI Search, OpenAI) **without storing any credentials**.

| Identity | Belongs to | Needs access to | Role |
|---|---|---|---|
| Function App MI | `rag-func-<suffix>` | Key Vault | `Key Vault Secrets User` |
| Function App MI | `rag-func-<suffix>` | Storage Account | `Storage Blob Data Contributor` |
| Function App MI | `rag-func-<suffix>` | Azure OpenAI | `Cognitive Services OpenAI User` |
| Function App MI | `rag-func-<suffix>` | Azure AI Search | `Search Index Data Contributor` + `Search Service Contributor` |
| App Service MI | `rag-api-<suffix>` | Key Vault | `Key Vault Secrets User` |
| App Service MI | `rag-api-<suffix>` | Azure OpenAI | `Cognitive Services OpenAI User` |
| App Service MI | `rag-api-<suffix>` | Azure AI Search | `Search Index Data Reader` |

> **Why managed identities matter:** no API keys in code or config. The Bicep template wires all of this up — your Python code just uses `DefaultAzureCredential()` from the `azure-identity` SDK.

---

## 4. Repository structure

Create this exact folder layout. Claude Code should generate every file shown.

```
rag-sandbox/
├── README.md                          # Project overview, quick start
├── .gitignore                         # Python, Azure, IDE ignores
├── .env.example                       # Template for local dev env vars
│
├── infra/                             # Infrastructure as Code
│   ├── main.bicep                     # Top-level template
│   ├── main.parameters.json           # Parameter values
│   ├── main.parameters.example.json   # Safe-to-commit template
│   └── modules/
│       ├── storage.bicep
│       ├── keyvault.bicep
│       ├── openai.bicep
│       ├── search.bicep
│       ├── functionapp.bicep
│       ├── appservice.bicep
│       └── monitoring.bicep
│
├── functions/                         # Azure Functions (ingestion)
│   ├── host.json
│   ├── local.settings.json.example
│   ├── requirements.txt
│   ├── function_app.py                # Function entry point
│   ├── blob_client.py                 # Blob Storage source wrapper
│   ├── chunker.py                     # Text splitting logic
│   ├── embedder.py                    # Azure OpenAI embedding client
│   └── indexer.py                     # Azure AI Search push client
│
├── api/                               # Chat API (App Service)
│   ├── requirements.txt
│   ├── main.py                        # FastAPI app
│   ├── rag.py                         # Retrieval + generation logic
│   ├── search_client.py               # AI Search query wrapper
│   └── Dockerfile                     # Optional, if using Container Apps
│
└── scripts/
    ├── deploy.sh                      # End-to-end deployment
    ├── seed_index.sh                  # Manually trigger ingestion for testing
    └── teardown.sh                    # Delete the resource group
```

---

## 5. Bicep templates — detailed requirements

### 5.1 `main.bicep` — top-level

**Parameters (all required unless noted):**
- `location` — string, default `uksouth`
- `environmentName` — string, default `sandbox`
- `openAiEmbeddingModel` — string, default `text-embedding-3-small`
- `openAiChatModel` — string, default `gpt-4o`

**Variables:**
- `suffix` — `uniqueString(resourceGroup().id)` truncated to 6 chars
- Resource names derived from `suffix`

**Modules to call in order:**
1. `monitoring.bicep` (Log Analytics + App Insights — needed by Functions and App Service)
2. `storage.bicep`
3. `keyvault.bicep`
4. `openai.bicep` (with two `deployments` child resources: embedding model + chat model)
5. `search.bicep`
6. `functionapp.bicep` (with MI enabled, app settings pointing to all other resources)
7. `appservice.bicep` (with MI enabled, app settings pointing to OpenAI + Search)
8. Role assignments (separate resource declarations at the end of `main.bicep`)

**Outputs:**
- `functionAppName`
- `appServiceUrl`
- `openAiEndpoint`
- `searchEndpoint`
- `keyVaultName`
- `storageAccountName`

### 5.2 Module-level requirements

**`storage.bicep`:**
- StorageV2, Standard_LRS
- Containers: `input-files`, `raw-files`, `chunks` (all private access)
- Enable blob soft delete (7 days)
- Disable public blob access at the account level

**`keyvault.bicep`:**
- Standard SKU
- RBAC authorization model (not access policies)
- Soft delete + purge protection enabled
- No secrets required for sandbox (all auth handled by managed identity)
- Available to store additional secrets if required for production extensions

**`openai.bicep`:**
- Kind: `OpenAI`, SKU: `S0`
- Two deployments:
  - `text-embedding-3-small` — capacity 30 (TPM in thousands)
  - `gpt-4o` — capacity 10
- Public network access enabled (sandbox; tighten for prod)

**`search.bicep`:**
- SKU: `basic` (sufficient for sandbox; vector search included)
- 1 replica, 1 partition
- System-assigned managed identity enabled (lets Search call OpenAI for integrated vectorization if desired)
- **Note:** the vector index schema is created by application code, not Bicep — see Section 7.3

**`functionapp.bicep`:**
- Linux, Python 3.11
- Consumption plan (Y1) — cheapest for sandbox
- System-assigned managed identity
- App settings (no secrets — all via MI):
  - `AZURE_CLIENT_ID` (managed identity client ID — auto-resolved by `DefaultAzureCredential`)
  - `KEY_VAULT_URI`
  - `STORAGE_ACCOUNT_NAME`
  - `STORAGE_CONTAINER_INPUT` = `input-files`
  - `OPENAI_ENDPOINT`
  - `OPENAI_EMBEDDING_DEPLOYMENT`
  - `SEARCH_ENDPOINT`
  - `SEARCH_INDEX_NAME` = `documents`
  - `APPLICATIONINSIGHTS_CONNECTION_STRING`

**`appservice.bicep`:**
- Linux, Python 3.11
- Plan: `B1` (basic tier — cheap, always-on for sandbox)
- System-assigned managed identity
- Startup command: `gunicorn -w 2 -k uvicorn.workers.UvicornWorker main:app`
- App settings:
  - `OPENAI_ENDPOINT`
  - `OPENAI_CHAT_DEPLOYMENT`
  - `OPENAI_EMBEDDING_DEPLOYMENT`
  - `SEARCH_ENDPOINT`
  - `SEARCH_INDEX_NAME`
  - `APPLICATIONINSIGHTS_CONNECTION_STRING`

**Role assignments in `main.bicep`:** declare each as a `Microsoft.Authorization/roleAssignments@2022-04-01` resource with the role definition GUIDs (see Section 3.2 table).

---

## 6. Application code — detailed requirements

### 6.1 Ingestion function (`functions/function_app.py`)

**Trigger:** HTTP trigger for initial sandbox testing. Optionally replace with a Blob trigger on the `input-files` container (processes files automatically on upload) for production.

**Behaviour:**
1. Accept POST with body `{ "fileName": "report.pdf" }` (or list all blobs in `input-files` if no name given)
2. Use `blob_client.download_file(fileName)` to fetch the file as bytes from the `input-files` container
3. Save a copy to blob container `raw-files` (audit trail)
4. Extract text:
   - `.txt`, `.md` → decode utf-8
   - `.pdf` → use `pypdf`
   - `.docx` → use `python-docx`
5. Pass text to `chunker.chunk(text, chunk_size=500, overlap=50)` — token-based splitting via `tiktoken`
6. For each chunk: call `embedder.embed(chunk_text)` → returns 1536-dim vector
7. For each chunk: build a search document and push to AI Search via `indexer.upload(docs)`

**Chunk schema (the document pushed to AI Search):**
```python
{
    "id": f"{file_id}_{chunk_index}",   # unique key
    "fileName": "report.pdf",
    "chunkIndex": 0,
    "content": "the actual chunk text...",
    "contentVector": [0.123, -0.456, ...],   # 1536 floats
    "sourceUrl": "https://<storage-account>.blob.core.windows.net/input-files/report.pdf",
    "ingestedAt": "2026-05-27T10:30:00Z"
}
```

### 6.2 Blob Storage client (`functions/blob_client.py`)

Uses `DefaultAzureCredential` — the Function App's managed identity is granted `Storage Blob Data Contributor` on the Storage Account, so no connection strings or SAS tokens are needed:

```python
import os
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient

class BlobSourceClient:
    def __init__(self):
        account_name = os.environ["STORAGE_ACCOUNT_NAME"]
        self.container = os.environ.get("STORAGE_CONTAINER_INPUT", "input-files")
        credential = DefaultAzureCredential()
        self.service = BlobServiceClient(
            account_url=f"https://{account_name}.blob.core.windows.net",
            credential=credential,
        )

    def list_files(self) -> list[str]:
        container_client = self.service.get_container_client(self.container)
        return [b.name for b in container_client.list_blobs()]

    def download_file(self, file_name: str) -> bytes:
        blob_client = self.service.get_blob_client(self.container, file_name)
        return blob_client.download_blob().readall()

    def get_blob_url(self, file_name: str) -> str:
        account_name = os.environ["STORAGE_ACCOUNT_NAME"]
        return f"https://{account_name}.blob.core.windows.net/{self.container}/{file_name}"
```

### 6.3 Vector index — created by code, not Bicep

On first run, the indexer should check if the `documents` index exists; if not, create it with this schema:

```python
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    SearchIndex, SimpleField, SearchableField, SearchField,
    SearchFieldDataType, VectorSearch, HnswAlgorithmConfiguration,
    VectorSearchProfile
)

fields = [
    SimpleField(name="id", type=SearchFieldDataType.String, key=True),
    SimpleField(name="fileName", type=SearchFieldDataType.String, filterable=True),
    SimpleField(name="chunkIndex", type=SearchFieldDataType.Int32),
    SearchableField(name="content", type=SearchFieldDataType.String),
    SearchField(
        name="contentVector",
        type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
        searchable=True,
        vector_search_dimensions=1536,
        vector_search_profile_name="hnsw-profile"
    ),
    SimpleField(name="sourceUrl", type=SearchFieldDataType.String),
    SimpleField(name="ingestedAt", type=SearchFieldDataType.DateTimeOffset, filterable=True, sortable=True),
]

vector_search = VectorSearch(
    algorithms=[HnswAlgorithmConfiguration(name="hnsw-config")],
    profiles=[VectorSearchProfile(name="hnsw-profile", algorithm_configuration_name="hnsw-config")]
)

index = SearchIndex(name="documents", fields=fields, vector_search=vector_search)
client.create_or_update_index(index)
```

### 6.4 Chat API (`api/main.py`)

FastAPI app, single endpoint `POST /chat`:
```python
from fastapi import FastAPI
from pydantic import BaseModel
from rag import answer_question

app = FastAPI(title="RAG Chat API")

class Question(BaseModel):
    question: str
    top_k: int = 5

@app.get("/health")
def health(): return {"status": "ok"}

@app.post("/chat")
def chat(q: Question):
    answer, sources = answer_question(q.question, top_k=q.top_k)
    return {"answer": answer, "sources": sources}
```

**`api/rag.py` behaviour:**
1. Embed the user question via Azure OpenAI
2. Query AI Search with vector search (top-k = 5 by default)
3. Build a prompt: system message + retrieved chunks as context + user question
4. Call GPT-4o via Azure OpenAI chat completions
5. Return the answer plus the list of `fileName` + `chunkIndex` for citations

### 6.5 `requirements.txt` files

**`functions/requirements.txt`:**
```
azure-functions>=1.18
azure-identity>=1.16
azure-storage-blob>=12.19
azure-keyvault-secrets>=4.8
azure-search-documents>=11.5
openai>=1.30
pypdf>=4.2
python-docx>=1.1
tiktoken>=0.7
```

**`api/requirements.txt`:**
```
fastapi>=0.110
uvicorn[standard]>=0.29
gunicorn>=21.2
azure-identity>=1.16
azure-search-documents>=11.5
openai>=1.30
pydantic>=2.6
```

---

## 7. Step-by-step deployment instructions for Claude Code

> Run these in order. Each step is independent enough that failure can be retried without redoing earlier steps.

### Step 1 — Verify prerequisites
```bash
az --version          # Azure CLI present
func --version        # Functions Core Tools v4
python --version      # 3.11+
az bicep version      # Bicep present (az bicep install if missing)
```

### Step 2 — Sign in and select subscription
```bash
az login
az account list --output table
az account set --subscription "<subscription-name-or-id>"
```

### Step 3 — Create the resource group
```bash
az group create --name rag-sandbox-rg --location uksouth
```

### Step 4 — Deploy infrastructure
```bash
cd infra

az deployment group create \
  --resource-group rag-sandbox-rg \
  --template-file main.bicep
```
This will take **5–10 minutes**. Capture the outputs — you'll need the Function App name, App Service URL, and Storage Account name.

### Step 5 — Verify role assignments propagated
Azure RBAC can take 1–2 minutes to propagate. Verify with:
```bash
az role assignment list --assignee <function-app-principal-id> --output table
```

### Step 6 — Upload source files to Blob Storage
Upload the files you want to ingest into the `input-files` container:
```bash
STORAGE_ACCOUNT=$(az deployment group show \
  -g rag-sandbox-rg -n main \
  --query properties.outputs.storageAccountName.value -o tsv)

az storage blob upload \
  --account-name "$STORAGE_ACCOUNT" \
  --container-name input-files \
  --name "your-test-file.pdf" \
  --file /path/to/your-test-file.pdf \
  --auth-mode login
```

### Step 7 — Deploy the Functions code
```bash
cd functions
func azure functionapp publish <function-app-name> --python
```

### Step 8 — Deploy the App Service code
```bash
cd api
# Zip and deploy
zip -r ../api.zip . -x "*.pyc" "__pycache__/*" ".venv/*"
az webapp deploy --resource-group rag-sandbox-rg \
                 --name <app-service-name> \
                 --src-path ../api.zip --type zip
```

### Step 9 — Trigger ingestion
```bash
# Find the function URL with key
FUNC_URL=$(az functionapp function show \
  --resource-group rag-sandbox-rg \
  --name <function-app-name> \
  --function-name ingest \
  --query invokeUrlTemplate -o tsv)

curl -X POST "$FUNC_URL" -H "Content-Type: application/json" \
  -d '{"fileName": "your-test-file.pdf"}'
```

To ingest all files in the `input-files` container, omit the body:
```bash
curl -X POST "$FUNC_URL" -H "Content-Type: application/json" -d '{}'
```

### Step 10 — Test the chat API
```bash
curl -X POST "https://<app-service-name>.azurewebsites.net/chat" \
  -H "Content-Type: application/json" \
  -d '{"question": "What does the document say about X?"}'
```

### Step 11 — Tear down (when you're done with the sandbox)
```bash
az group delete --name rag-sandbox-rg --yes --no-wait
```
> **Key Vault soft-delete note:** the Key Vault will linger in a soft-deleted state for 90 days. To redeploy with the same name, either purge it (`az keyvault purge --name <name>`) or use a different suffix.

---

## 8. Local development setup

For iterating on the Python code without redeploying every time:

### Functions (local)
```bash
cd functions
cp local.settings.json.example local.settings.json
# Edit local.settings.json with values from the deployed resources
# Use `az functionapp config appsettings list` to retrieve them
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
func start
```

Then trigger locally:
```bash
curl -X POST http://localhost:7071/api/ingest -d '{"fileName":"test.pdf"}'
```

### API (local)
```bash
cd api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# Set env vars (see .env.example)
export OPENAI_ENDPOINT="https://<your-openai>.openai.azure.com"
export OPENAI_CHAT_DEPLOYMENT="gpt-4o"
export OPENAI_EMBEDDING_DEPLOYMENT="text-embedding-3-small"
export SEARCH_ENDPOINT="https://<your-search>.search.windows.net"
export SEARCH_INDEX_NAME="documents"
# For local dev, `az login` provides credentials via DefaultAzureCredential
uvicorn main:app --reload
```

### Local `.env.example`
```
STORAGE_ACCOUNT_NAME=ragstor<suffix>
STORAGE_CONTAINER_INPUT=input-files
OPENAI_ENDPOINT=https://<your-openai>.openai.azure.com
OPENAI_EMBEDDING_DEPLOYMENT=text-embedding-3-small
OPENAI_CHAT_DEPLOYMENT=gpt-4o
SEARCH_ENDPOINT=https://<your-search>.search.windows.net
SEARCH_INDEX_NAME=documents
```

> **Local auth:** `DefaultAzureCredential` falls back to your `az login` identity when no managed identity is present, so as long as your user account has the required roles on Storage, OpenAI, and Search resources, local dev works without any secrets. Grant yourself the same roles listed in Section 3.2.

---

## 9. Cost estimate (sandbox, low usage)

| Resource | Approx. monthly cost (USD) |
|---|---|
| Azure OpenAI (pay-per-token) | $5–20 depending on usage |
| AI Search Basic | ~$75 |
| App Service B1 | ~$13 |
| Functions Consumption | <$1 (first 1M executions free) |
| Storage | <$1 |
| Key Vault | <$1 |
| Application Insights | <$2 (5GB free tier) |
| **Total** | **~$100/month** |

The biggest line item is AI Search. For a true throwaway sandbox, you can use the **Free tier** of AI Search — but it's limited to 50MB total storage and 3 indexes. Switch the SKU in `search.bicep` if cost is critical, but be aware it has no SLA.

---

## 10. Security checklist (production hardening)

This spec is sandbox-grade. Before moving to production, do at minimum:

- [ ] Enable private endpoints on Storage, Key Vault, OpenAI, AI Search
- [ ] Disable public network access on all data services
- [ ] Put App Service behind Azure Front Door or APIM with WAF
- [ ] Require authentication on the chat API (Entra ID auth, or API key minimum)
- [ ] Switch to user-assigned managed identities (easier lifecycle management at scale)
- [ ] Enable diagnostic settings → Log Analytics for every resource
- [ ] Set Key Vault network restrictions (allow only Function/App Service VNet)
- [ ] Restrict the `input-files` container to uploads by authorised identities only (e.g. a dedicated uploader service principal or specific user roles)
- [ ] Enable versioning and immutability policies on `input-files` to prevent accidental overwrites
- [ ] Add an Azure Policy assignment to enforce tag standards on the RG

---

## 11. Acceptance criteria

Claude Code should consider this build complete when:

1. `az group show --name rag-sandbox-rg` returns the group with all 9 resources from Section 1
2. `az deployment group list -g rag-sandbox-rg` shows a `Succeeded` deployment
3. The Function App responds 200 to a health check
4. The App Service `/health` endpoint returns `{"status": "ok"}`
5. Triggering the ingestion function with a file that has been uploaded to the `input-files` container results in:
   - A copy of the file appearing in the `raw-files` blob container
   - One or more documents appearing in the `documents` search index (verify via Azure portal → Search → Search Explorer)
6. `POST /chat` with a question relevant to the ingested file returns an answer that references the file
7. All secrets in the deployed resources are either Key Vault references or absent (no plain-text API keys in app settings)

---

## 12. Troubleshooting cheat sheet

| Symptom | Likely cause | Fix |
|---|---|---|
| `404 BlobNotFound` when downloading | File not yet uploaded to `input-files`, or wrong container name | Verify with `az storage blob list --container-name input-files` |
| `403 AuthorizationPermissionMismatch` from Storage | Managed identity role not yet propagated, or wrong identity assigned | Wait 2 min, retry; verify with `az role assignment list --assignee <func-principal-id>` |
| `401 Unauthorized` from OpenAI | Managed identity role not propagated yet | Wait 2 min, retry; verify with `az role assignment list` |
| `KeyVaultReferenceNotFound` in Function settings | MI doesn't have `Key Vault Secrets User` role | Add via Bicep or `az role assignment create` |
| Vector search returns no results | Index schema not created, or embeddings dimension mismatch | Confirm index `contentVector` dimensions = 1536 (for `text-embedding-3-small`) |
| Function deployment hangs | Wrong Python version or missing `requirements.txt` | Confirm `func` uses Python 3.11; check `host.json` is present |
| `Quota exceeded` on OpenAI deployment | Region capacity full | Try a different region or request quota increase in Azure portal |
| Blobs uploaded but ingestion processes nothing | File name contains spaces or special characters | URL-encode the file name, or use simple alphanumeric names |

---

## Appendix A — Useful Azure CLI commands

```bash
# Watch Function App logs live
az functionapp log tail -g rag-sandbox-rg -n <function-app-name>

# Watch App Service logs live
az webapp log tail -g rag-sandbox-rg -n <app-service-name>

# List blobs in input-files container
az storage blob list \
  --account-name <storage-account-name> \
  --container-name input-files \
  --auth-mode login \
  --query "[].name" -o tsv

# Upload a file for ingestion
az storage blob upload \
  --account-name <storage-account-name> \
  --container-name input-files \
  --name <filename> \
  --file <local-path> \
  --auth-mode login

# Show OpenAI deployments
az cognitiveservices account deployment list \
  -g rag-sandbox-rg -n <openai-name> -o table

# Query the search index from CLI
curl -X POST "https://<search-name>.search.windows.net/indexes/documents/docs/search?api-version=2024-07-01" \
  -H "Content-Type: application/json" \
  -H "api-key: $(az search admin-key show -g rag-sandbox-rg --service-name <search-name> --query primaryKey -o tsv)" \
  -d '{"search": "*", "top": 5}'
```

---

**End of spec.** Hand this to Claude Code with the instruction: *"Implement this spec in full. Generate every file in the repository structure, deploy the infrastructure, and verify against the acceptance criteria in Section 11."*
