# Infrastructure Report: RAG Pipeline on Azure
**Resource Group:** `rag-sandbox-rg`  
**Subscription:** `<your-subscription-id>`  
**Primary Region:** UK South | **Compute Region:** Canada Central  
**Generated:** 2026-06-02  
**Auth Model:** API Keys via Key Vault (Contributor-compatible)

---

## Permission Model: Owner vs Contributor

This deployment is designed to run entirely with **Contributor** permissions. Here is the key difference:

| Action | Owner | Contributor |
|---|---|---|
| Create / manage resources | ✅ | ✅ |
| Set app settings & deploy code | ✅ | ✅ |
| Get storage keys, OpenAI keys, Search keys | ✅ | ✅ |
| Set Key Vault access policies | ✅ | ✅ |
| **`az role assignment create`** (RBAC roles) | ✅ | ❌ **DENIED** |

The original design used `DefaultAzureCredential` (managed identity tokens) everywhere, which required `az role assignment create` — an Owner-only action. This version replaces every identity-based credential with **API keys stored in Azure Key Vault**, which a Contributor can fully manage.

### What changed in the code

| File | Before (Owner) | After (Contributor) |
|---|---|---|
| `blob_client.py` | `DefaultAzureCredential()` + account URL | `BlobServiceClient.from_connection_string()` |
| `embedder.py` | `DefaultAzureCredential()` + token provider | `api_key=os.environ["OPENAI_API_KEY"]` |
| `indexer.py` | `DefaultAzureCredential()` | `AzureKeyCredential(os.environ["SEARCH_API_KEY"])` |
| `api/rag.py` | `DefaultAzureCredential()` + token provider | `api_key=os.environ["OPENAI_API_KEY"]` |
| `api/search_client.py` | `DefaultAzureCredential()` | `AzureKeyCredential(os.environ["SEARCH_API_KEY"])` |

### What changed in the infrastructure

| Step | Before (Owner) | After (Contributor) |
|---|---|---|
| Key Vault auth model | RBAC (`enable-rbac-authorization=true`) | Access Policies (`enable-rbac-authorization=false`) |
| Granting app access to KV | `az role assignment create` (Owner only) | `az keyvault set-policy` (Contributor can do this) |
| App settings | Direct env var values | Key Vault references: `@Microsoft.KeyVault(VaultName=...;SecretName=...)` |
| RBAC role assignments | Required for all services | **Not required at all** |

---

## Resources Deployed

| Resource | Name | Type | Region | SKU |
|---|---|---|---|---|
| Resource Group | `rag-sandbox-rg` | Container | UK South | — |
| Storage Account | `ragstor<suffix>` | Blob Storage | UK South | Standard LRS |
| Azure OpenAI | `rag-openai-<suffix>` | Cognitive Services | UK South | S0 |
| Azure AI Search | `rag-search-<suffix>` | Search Service | UK South | Basic |
| Key Vault | `rag-kv-<suffix>` | Key Vault | UK South | Standard |
| Log Analytics Workspace | `rag-law-<suffix>` | Monitoring | UK South | — |
| Application Insights | `rag-appi-<suffix>` | Monitoring | UK South | — |
| App Service Plan (API) | `rag-plan-<suffix>` | Compute Plan | Canada Central | F1 Free |
| App Service Plan (Func) | `rag-func-<suffix>-plan` | Compute Plan | Canada Central | B1 Basic |
| App Service | `rag-api-<suffix>` | Web App (Linux) | Canada Central | — |
| Function App | `rag-func-<suffix>` | Function App (Linux) | Canada Central | — |
| Storage Account (Func) | `ragsandboxrg8d3a` | Blob Storage | Canada Central | Standard LRS |

### Model Deployments (Azure OpenAI)
| Deployment Name | Model | Version | SKU | Capacity (TPM) |
|---|---|---|---|---|
| `text-embedding-3-small` | text-embedding-3-small | 1 | GlobalStandard | 30K |
| `gpt-4o` | gpt-4o | 2024-11-20 | GlobalStandard | 10K |

### Storage Containers (`ragstor<suffix>`)
| Container | Purpose |
|---|---|
| `input-files` | Drop zone — source documents uploaded here |
| `raw-files` | Audit copies of originals + chunk JSON debug files |
| `chunks` | Reserved for chunked output |
| `azure-webjobs-hosts` | Azure Functions runtime metadata |
| `azure-webjobs-secrets` | Azure Functions key storage |

---

## Step-by-Step: How to Build This From Scratch (Contributor permissions)

### Step 1 — Create the Resource Group
```bash
az group create --name rag-sandbox-rg --location uksouth
```
**Why:** A resource group is a logical container that holds all related Azure resources. It gives you a single unit for billing, access control, and teardown (`az group delete` removes everything at once). Creating a resource group only requires Contributor at the subscription level.

---

### Step 2 — Create the Storage Account and Containers
```bash
az storage account create \
  --name ragstor<suffix> \
  --resource-group rag-sandbox-rg \
  --location uksouth \
  --sku Standard_LRS \
  --kind StorageV2

# Get the connection string — Contributor can do this
STORAGE_CONN=$(az storage account show-connection-string \
  --name ragstor<suffix> --resource-group rag-sandbox-rg \
  --query connectionString -o tsv)

# Create containers using the key (no RBAC needed)
for container in input-files raw-files chunks; do
  az storage container create \
    --account-name ragstor<suffix> \
    --name $container \
    --connection-string "$STORAGE_CONN"
done
```
**Why:** Blob Storage is the document drop zone. Source PDFs are uploaded to `input-files`. The Function App reads from and writes to this account. Using `--connection-string` avoids any need for RBAC role assignments — the connection string includes the account key which grants full access.

---

### Step 3 — Create Azure OpenAI and Deploy Models
```bash
az cognitiveservices account create \
  --name rag-openai-<suffix> \
  --resource-group rag-sandbox-rg \
  --location uksouth \
  --kind OpenAI \
  --sku S0

# Get the API key — Contributor can do this
OPENAI_KEY=$(az cognitiveservices account keys list \
  --name rag-openai-<suffix> --resource-group rag-sandbox-rg \
  --query key1 -o tsv)

# Deploy embedding model
az cognitiveservices account deployment create \
  --name rag-openai-<suffix> --resource-group rag-sandbox-rg \
  --deployment-name text-embedding-3-small \
  --model-name text-embedding-3-small \
  --model-version 1 --model-format OpenAI \
  --sku-capacity 30 --sku-name GlobalStandard

# Deploy chat model
az cognitiveservices account deployment create \
  --name rag-openai-<suffix> --resource-group rag-sandbox-rg \
  --deployment-name gpt-4o \
  --model-name gpt-4o \
  --model-version "2024-11-20" --model-format OpenAI \
  --sku-capacity 10 --sku-name GlobalStandard
```
**Why:** Azure OpenAI provides `text-embedding-3-small` (converts text to 1536-dim vectors) and `gpt-4o` (generates the final grounded answer). API key auth is used instead of managed identity — a Contributor can list keys with `az cognitiveservices account keys list` without any role assignment.

---

### Step 4 — Create Azure AI Search
```bash
az search service create \
  --name rag-search-<suffix> \
  --resource-group rag-sandbox-rg \
  --location uksouth \
  --sku Basic

# Get the admin key — Contributor can do this
SEARCH_KEY=$(az search admin-key show \
  --service-name rag-search-<suffix> --resource-group rag-sandbox-rg \
  --query primaryKey -o tsv)
```
**Why:** Azure AI Search is the vector database. It stores each document chunk alongside its 1536-dim embedding. At query time, a kNN (HNSW) search finds the most semantically similar chunks. The admin API key is used for both index creation (Function App) and querying (App Service) — no RBAC needed. Note: the default auth is `apiKeyOnly` which is exactly what we want here.

---

### Step 5 — Create Key Vault with Access Policies
```bash
az keyvault create \
  --name rag-kv-<suffix> \
  --resource-group rag-sandbox-rg \
  --location uksouth \
  --sku standard \
  --enable-rbac-authorization false   # Access policy mode — Contributor can manage this
```
**Why:** Key Vault is the secure store for all API keys and connection strings. With `--enable-rbac-authorization false`, access is controlled via **vault access policies** rather than Azure AD role assignments. This is critical — a Contributor can call `az keyvault set-policy`, but cannot call `az role assignment create`. Never put raw keys in app settings or source code.

```bash
# Grant yourself access to manage secrets
DEPLOYER_OID=$(az ad signed-in-user show --query id -o tsv)
az keyvault set-policy --name rag-kv-<suffix> \
  --object-id "$DEPLOYER_OID" \
  --secret-permissions get list set delete

# Store all secrets
az keyvault secret set --vault-name rag-kv-<suffix> \
  --name "openai-api-key" --value "$OPENAI_KEY"
az keyvault secret set --vault-name rag-kv-<suffix> \
  --name "search-api-key" --value "$SEARCH_KEY"
az keyvault secret set --vault-name rag-kv-<suffix> \
  --name "storage-connection-string" --value "$STORAGE_CONN"
```

---

### Step 6 — Create Log Analytics Workspace
```bash
az monitor log-analytics workspace create \
  --resource-group rag-sandbox-rg \
  --workspace-name rag-law-<suffix> \
  --location uksouth
```
**Why:** Central log aggregation. All application logs, metrics, and traces are piped here from both the Function App and App Service. It is the backend store that Application Insights queries for dashboards and alerts.

---

### Step 7 — Create Application Insights
```bash
WORKSPACE_ID=$(az monitor log-analytics workspace show \
  --resource-group rag-sandbox-rg --workspace-name rag-law-<suffix> \
  --query id -o tsv)

az monitor app-insights component create \
  --app rag-appi-<suffix> \
  --resource-group rag-sandbox-rg \
  --location uksouth \
  --workspace "$WORKSPACE_ID"

APPINSIGHTS_CONN=$(az monitor app-insights component show \
  --app rag-appi-<suffix> --resource-group rag-sandbox-rg \
  --query connectionString -o tsv)
```
**Why:** Application Insights provides structured telemetry — request traces, exceptions, dependency call durations, and live metrics for both apps. Wired in via `APPLICATIONINSIGHTS_CONNECTION_STRING`. It tells you exactly which step in the pipeline is slow or failing.

---

### Step 8 — Create App Service Plans
```bash
# Function App plan — B1 Basic required for managed identity + custom startup
az appservice plan create \
  --name rag-func-<suffix>-plan \
  --resource-group rag-sandbox-rg \
  --location canadacentral \
  --is-linux --sku B1

# Chat API plan — F1 Free sufficient for sandbox
az appservice plan create \
  --name rag-plan-<suffix> \
  --resource-group rag-sandbox-rg \
  --location canadacentral \
  --is-linux --sku F1
```
**Why:** App Service Plans are the underlying compute (VMs) your apps run on. You pay for the plan, not per app. B1 Basic is the minimum tier that supports Key Vault references in app settings and always-on execution.

---

### Step 9 — Create the Function App (Ingest Pipeline)
```bash
az functionapp create \
  --name rag-func-<suffix> \
  --resource-group rag-sandbox-rg \
  --plan rag-func-<suffix>-plan \
  --runtime python --runtime-version 3.11 \
  --storage-account ragstor<suffix> \
  --assign-identity '[system]' \
  --app-insights rag-appi-<suffix>

# Get the managed identity object ID for Key Vault access policy
FUNC_OID=$(az functionapp identity show \
  --name rag-func-<suffix> --resource-group rag-sandbox-rg \
  --query principalId -o tsv)

# Grant Function App read access to Key Vault secrets (access policy — Contributor can do this)
az keyvault set-policy --name rag-kv-<suffix> \
  --object-id "$FUNC_OID" \
  --secret-permissions get list

# Set app settings using Key Vault references
az functionapp config appsettings set \
  --name rag-func-<suffix> --resource-group rag-sandbox-rg \
  --settings \
    STORAGE_CONTAINER_INPUT=input-files \
    STORAGE_ACCOUNT_NAME=ragstor<suffix> \
    "STORAGE_CONNECTION_STRING=@Microsoft.KeyVault(VaultName=rag-kv-<suffix>;SecretName=storage-connection-string)" \
    OPENAI_ENDPOINT=https://rag-openai-<suffix>.openai.azure.com/ \
    "OPENAI_API_KEY=@Microsoft.KeyVault(VaultName=rag-kv-<suffix>;SecretName=openai-api-key)" \
    OPENAI_EMBEDDING_DEPLOYMENT=text-embedding-3-small \
    SEARCH_ENDPOINT=https://rag-search-<suffix>.search.windows.net \
    "SEARCH_API_KEY=@Microsoft.KeyVault(VaultName=rag-kv-<suffix>;SecretName=search-api-key)" \
    SEARCH_INDEX_NAME=documents \
    "APPLICATIONINSIGHTS_CONNECTION_STRING=$APPINSIGHTS_CONN" \
    FUNCTIONS_WORKER_RUNTIME=python \
    SCM_DO_BUILD_DURING_DEPLOYMENT=true
```
**Why:** The Function App hosts the `/api/ingest` endpoint. It downloads files from blob storage, chunks text into ~500-token overlapping segments, calls the embedding model for each chunk, and uploads all vectors to AI Search. The `@Microsoft.KeyVault(...)` syntax in app settings is called a **Key Vault reference** — at runtime Azure resolves it by fetching the secret using the app's managed identity. The app never sees the raw key value.

---

### Step 10 — Create the App Service (Chat API)
```bash
az webapp create \
  --name rag-api-<suffix> \
  --resource-group rag-sandbox-rg \
  --plan rag-plan-<suffix> \
  --runtime "PYTHON:3.11" \
  --assign-identity '[system]'

# Set startup command
az webapp config set \
  --name rag-api-<suffix> --resource-group rag-sandbox-rg \
  --startup-file "gunicorn -w 2 -k uvicorn.workers.UvicornWorker main:app"

# Get the managed identity object ID for Key Vault access policy
API_OID=$(az webapp identity show \
  --name rag-api-<suffix> --resource-group rag-sandbox-rg \
  --query principalId -o tsv)

# Grant App Service read access to Key Vault secrets (access policy — Contributor can do this)
az keyvault set-policy --name rag-kv-<suffix> \
  --object-id "$API_OID" \
  --secret-permissions get list

# Set app settings using Key Vault references
az webapp config appsettings set \
  --name rag-api-<suffix> --resource-group rag-sandbox-rg \
  --settings \
    OPENAI_ENDPOINT=https://rag-openai-<suffix>.openai.azure.com/ \
    "OPENAI_API_KEY=@Microsoft.KeyVault(VaultName=rag-kv-<suffix>;SecretName=openai-api-key)" \
    OPENAI_CHAT_DEPLOYMENT=gpt-4o \
    OPENAI_EMBEDDING_DEPLOYMENT=text-embedding-3-small \
    SEARCH_ENDPOINT=https://rag-search-<suffix>.search.windows.net \
    "SEARCH_API_KEY=@Microsoft.KeyVault(VaultName=rag-kv-<suffix>;SecretName=search-api-key)" \
    SEARCH_INDEX_NAME=documents \
    "APPLICATIONINSIGHTS_CONNECTION_STRING=$APPINSIGHTS_CONN" \
    SCM_DO_BUILD_DURING_DEPLOYMENT=true
```
**Why:** The App Service hosts the FastAPI chat application. `POST /chat` accepts a question, embeds it, runs a kNN vector search against AI Search, and asks GPT-4o to answer using the retrieved chunks as context. The Swagger UI is at `/docs`.

---

### Step 11 — Deploy Application Code
```bash
# Function App
cd rag-sandbox/functions
func azure functionapp publish rag-func-<suffix> --python

# App Service — use SCM zipdeploy (publishing credentials, no RBAC needed)
cd rag-sandbox/api
zip -r /tmp/api.zip . -x "*.pyc" "__pycache__/*" ".venv/*"

CREDS=$(az webapp deployment list-publishing-credentials \
  --name rag-api-<suffix> --resource-group rag-sandbox-rg \
  --query "{user:publishingUserName,pass:publishingPassword}" -o json)

curl -X POST "https://rag-api-<suffix>.scm.azurewebsites.net/api/zipdeploy" \
  -u "$(echo $CREDS | python3 -c "import sys,json;d=json.load(sys.stdin);print(d['user']+':'+d['pass'])")" \
  -H "Content-Type: application/octet-stream" \
  --data-binary @/tmp/api.zip
```

---

### Step 12 — Upload a Document and Run the Pipeline
```bash
# Upload a file using the storage key (Contributor has access to keys)
STORAGE_KEY=$(az storage account keys list \
  --account-name ragstor<suffix> --resource-group rag-sandbox-rg \
  --query "[0].value" -o tsv)

az storage blob upload \
  --account-name ragstor<suffix> \
  --container-name input-files \
  --name "your-document.pdf" \
  --file /path/to/your-document.pdf \
  --account-key "$STORAGE_KEY"

# Get the function key
FUNC_KEY=$(az functionapp keys list \
  --name rag-func-<suffix> --resource-group rag-sandbox-rg \
  --query "functionKeys.default" -o tsv)

# Trigger ingest
curl -X POST \
  "https://rag-func-<suffix>.azurewebsites.net/api/ingest?code=$FUNC_KEY" \
  -H "Content-Type: application/json" \
  -d '{"fileName": "your-document.pdf"}'

# Query the chat API
curl -X POST "https://rag-api-<suffix>.azurewebsites.net/chat" \
  -H "Content-Type: application/json" \
  -d '{"question": "Your question here"}'
```

---

## Key Vault Secrets Reference

| Secret Name | Value | Who reads it |
|---|---|---|
| `openai-api-key` | Azure OpenAI API key | Function App, App Service |
| `search-api-key` | AI Search admin key | Function App, App Service |
| `storage-connection-string` | Full storage connection string | Function App |

All three are injected as app settings using the `@Microsoft.KeyVault(...)` reference syntax. Azure resolves them at runtime using the app's managed identity + Key Vault access policy — the raw key values are never visible in the portal's app settings UI.

---

## Architecture Diagram (Mermaid)

Copy into [Excalidraw](https://excalidraw.com) → `+` → `Mermaid` to render.

```mermaid
flowchart TD
    subgraph User["👤 User"]
        U1([Upload Document])
        U2([Ask Question via /chat or /docs])
    end

    subgraph Storage["🗄️ Azure Blob Storage · ragstor<suffix> · UK South · Standard LRS"]
        S1[/"input-files\n(source documents)"/]
        S2[/"raw-files\n(audit copies + chunk JSON)"/]
    end

    subgraph KV["🔐 Key Vault · rag-kv-<suffix> · UK South\nAccess Policy mode (Contributor-compatible)"]
        KVS1["Secret: openai-api-key"]
        KVS2["Secret: search-api-key"]
        KVS3["Secret: storage-connection-string"]
    end

    subgraph IngestPlane["⚡ Ingest Plane · Canada Central"]
        subgraph FuncPlan["App Service Plan: rag-func-<suffix>-plan · B1 Basic"]
            FA["Azure Function App\nrag-func-<suffix> · Python 3.11\n/api/ingest (POST)\nAuth: Function key"]
        end
    end

    subgraph AIPlane["🧠 AI Services · UK South"]
        subgraph OpenAI["Azure OpenAI · rag-openai-<suffix> · S0"]
            EM["text-embedding-3-small\n1536 dims · 30K TPM"]
            CH["gpt-4o · 2024-11-20 · 10K TPM"]
        end
        subgraph Search["Azure AI Search · rag-search-<suffix> · Basic\napiKeyOnly auth"]
            IDX[("documents index\nHNSW vector search\ncontentVector: 1536 dims")]
        end
    end

    subgraph APIPlane["🌐 Chat API Plane · Canada Central"]
        subgraph APIPlan["App Service Plan: rag-plan-<suffix> · F1 Free"]
            AS["App Service · rag-api-<suffix>\nFastAPI + Gunicorn + Uvicorn · Python 3.11\nPOST /chat  ·  GET /docs"]
        end
    end

    subgraph Observability["📊 Observability · UK South"]
        LAW["Log Analytics Workspace\nrag-law-<suffix>"]
        APPI["Application Insights\nrag-appi-<suffix>"]
        LAW --> APPI
    end

    %% Secret resolution at startup
    FA -. "@Microsoft.KeyVault ref\n(access policy — no role assignment)" .-> KVS1
    FA -. "@Microsoft.KeyVault ref" .-> KVS2
    FA -. "@Microsoft.KeyVault ref" .-> KVS3
    AS -. "@Microsoft.KeyVault ref" .-> KVS1
    AS -. "@Microsoft.KeyVault ref" .-> KVS2

    %% Ingest flow
    U1 -->|"az storage blob upload\n(storage account key)"| S1
    S1 -->|"connection string"| FA
    FA -->|"audit copy + chunk JSON"| S2
    FA -->|"API key auth\nembed chunk text"| EM
    EM -->|"1536-dim vector"| FA
    FA -->|"API key auth\nupload docs + vectors"| IDX

    %% Chat flow
    U2 -->|"POST /chat\n{question}"| AS
    AS -->|"API key auth\nembed question"| EM
    EM -->|"question vector"| AS
    AS -->|"API key auth\nkNN vector search"| IDX
    IDX -->|"top-k chunks"| AS
    AS -->|"API key auth\nquestion + context"| CH
    CH -->|"grounded answer"| AS
    AS -->|"answer + sources"| U2

    %% Observability
    FA -. "traces + logs" .-> APPI
    AS -. "traces + logs" .-> APPI

    %% Styling
    classDef compute fill:#107C10,stroke:#0A5A0A,color:#fff
    classDef storage fill:#FFB900,stroke:#D48800,color:#000
    classDef ai fill:#6B2D8B,stroke:#4A1D6B,color:#fff
    classDef security fill:#D83B01,stroke:#A02B01,color:#fff
    classDef obs fill:#00B7C3,stroke:#008A94,color:#000

    class FA,AS compute
    class S1,S2 storage
    class EM,CH,IDX ai
    class KV,KVS1,KVS2,KVS3 security
    class LAW,APPI obs
```

---

## Design Decisions: Contributor vs Owner Trade-offs

| Decision | Contributor approach | Owner approach | Trade-off |
|---|---|---|---|
| **OpenAI auth** | API key in Key Vault | Managed identity + RBAC | Key must be rotated manually; identity is zero-credential |
| **AI Search auth** | Admin API key in Key Vault | Managed identity + RBAC | Admin key has full access; identity can be scoped read-only |
| **Storage auth** | Connection string in Key Vault | Managed identity + RBAC | Connection string never expires unless key is rotated |
| **Key Vault access** | Access policies | RBAC role assignments | Access policies are vault-scoped; RBAC is more granular |
| **Secret rotation** | Requires updating Key Vault secrets | Token auto-refreshes every hour | Contributor must coordinate key rotation across services |
| **Blast radius if KV secret leaks** | Full service access until rotated | Token expires in ~1 hour automatically | Managed identity is safer post-breach |

**Bottom line:** The Contributor approach is fully functional and reasonably secure for a sandbox/development environment. For production, the Owner approach with managed identities is preferred because credentials auto-expire and rotation is handled by the platform.
