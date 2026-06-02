@description('Azure region for the Function App')
param location string

@description('Name of the Function App')
param functionAppName string

@description('Name of the Storage Account (used for Function runtime metadata)')
param storageAccountName string

@description('Azure OpenAI endpoint URL')
param openAiEndpoint string

@description('Azure OpenAI embedding deployment name')
param openAiEmbeddingDeployment string

@description('Azure AI Search endpoint URL')
param searchEndpoint string

@description('Application Insights connection string')
param appInsightsConnectionString string

@description('Key Vault name — used to build @Microsoft.KeyVault(...) reference strings')
param keyVaultName string

@description('URL of the Chat API App Service — used by the /api/health check endpoint')
param appServiceUrl string

var hostingPlanName = '${functionAppName}-plan'

resource hostingPlan 'Microsoft.Web/serverfarms@2023-01-01' = {
  name: hostingPlanName
  location: location
  sku: {
    name: 'B1'     // B1 Basic — minimum tier that supports Key Vault references
    tier: 'Basic'
  }
  properties: {
    reserved: true  // Required for Linux
  }
}

resource functionApp 'Microsoft.Web/sites@2023-01-01' = {
  name: functionAppName
  location: location
  kind: 'functionapp,linux'
  identity: {
    type: 'SystemAssigned'  // Managed identity required for Key Vault reference resolution
  }
  properties: {
    serverFarmId: hostingPlan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'Python|3.11'
      appSettings: [
        // ── Function runtime ────────────────────────────────────────────────
        {
          name: 'FUNCTIONS_EXTENSION_VERSION'
          value: '~4'
        }
        {
          name: 'FUNCTIONS_WORKER_RUNTIME'
          value: 'python'
        }
        {
          // Connection-string auth (Contributor-safe).
          // Previously AzureWebJobsStorage__accountName used managed identity.
          name: 'AzureWebJobsStorage'
          value: '@Microsoft.KeyVault(VaultName=${keyVaultName};SecretName=storage-connection-string)'
        }
        // ── Storage ─────────────────────────────────────────────────────────
        {
          name: 'STORAGE_ACCOUNT_NAME'
          value: storageAccountName
        }
        {
          name: 'STORAGE_CONTAINER_INPUT'
          value: 'input-files'
        }
        {
          // Full connection string for BlobServiceClient.from_connection_string()
          name: 'STORAGE_CONNECTION_STRING'
          value: '@Microsoft.KeyVault(VaultName=${keyVaultName};SecretName=storage-connection-string)'
        }
        // ── Azure OpenAI ─────────────────────────────────────────────────────
        {
          name: 'OPENAI_ENDPOINT'
          value: openAiEndpoint
        }
        {
          name: 'OPENAI_API_KEY'
          value: '@Microsoft.KeyVault(VaultName=${keyVaultName};SecretName=openai-api-key)'
        }
        {
          name: 'OPENAI_EMBEDDING_DEPLOYMENT'
          value: openAiEmbeddingDeployment
        }
        // ── Azure AI Search ──────────────────────────────────────────────────
        {
          name: 'SEARCH_ENDPOINT'
          value: searchEndpoint
        }
        {
          name: 'SEARCH_API_KEY'
          value: '@Microsoft.KeyVault(VaultName=${keyVaultName};SecretName=search-api-key)'
        }
        {
          name: 'SEARCH_INDEX_NAME'
          value: 'documents'
        }
        // ── Observability ────────────────────────────────────────────────────
        {
          name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
          value: appInsightsConnectionString
        }
        // ── Health check ─────────────────────────────────────────────────────
        {
          // URL of the Chat API — used by /api/health to verify App Service connectivity
          name: 'APP_SERVICE_URL'
          value: appServiceUrl
        }
        {
          // Shared secret for calling /chat on the App Service from the health check
          name: 'CHAT_API_KEY'
          value: '@Microsoft.KeyVault(VaultName=${keyVaultName};SecretName=chat-api-key)'
        }
        // ── Build ────────────────────────────────────────────────────────────
        {
          name: 'SCM_DO_BUILD_DURING_DEPLOYMENT'
          value: 'true'
        }
        {
          name: 'ENABLE_ORYX_BUILD'
          value: 'true'
        }
      ]
    }
  }
}

output functionAppId  string = functionApp.id
output principalId    string = functionApp.identity.principalId
output functionAppName string = functionApp.name
