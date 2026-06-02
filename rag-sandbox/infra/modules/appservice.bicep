@description('Azure region for the App Service')
param location string

@description('Name of the App Service (chat API)')
param appServiceName string

@description('Name of the App Service Plan')
param appServicePlanName string

@description('Azure OpenAI endpoint URL')
param openAiEndpoint string

@description('Azure OpenAI chat model deployment name')
param openAiChatDeployment string

@description('Azure OpenAI embedding deployment name')
param openAiEmbeddingDeployment string

@description('Azure AI Search endpoint URL')
param searchEndpoint string

@description('Application Insights connection string')
param appInsightsConnectionString string

@description('Key Vault name — used to build @Microsoft.KeyVault(...) reference strings')
param keyVaultName string

resource appServicePlan 'Microsoft.Web/serverfarms@2023-01-01' = {
  name: appServicePlanName
  location: location
  sku: {
    name: 'F1'    // Free tier — sufficient for sandbox chat API
    tier: 'Free'
  }
  properties: {
    reserved: true  // Required for Linux
  }
}

resource appService 'Microsoft.Web/sites@2023-01-01' = {
  name: appServiceName
  location: location
  kind: 'app,linux'
  identity: {
    type: 'SystemAssigned'  // Managed identity required for Key Vault reference resolution
  }
  properties: {
    serverFarmId: appServicePlan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'Python|3.11'
      appCommandLine: 'gunicorn -w 2 -k uvicorn.workers.UvicornWorker main:app'
      appSettings: [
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
          name: 'OPENAI_CHAT_DEPLOYMENT'
          value: openAiChatDeployment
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
        // ── Auth ─────────────────────────────────────────────────────────────
        {
          // Required by the /chat endpoint — callers must supply X-API-Key header
          name: 'CHAT_API_KEY'
          value: '@Microsoft.KeyVault(VaultName=${keyVaultName};SecretName=chat-api-key)'
        }
        // ── Build ────────────────────────────────────────────────────────────
        {
          name: 'SCM_DO_BUILD_DURING_DEPLOYMENT'
          value: 'true'
        }
      ]
    }
  }
}

output appServiceId string = appService.id
output principalId  string = appService.identity.principalId
output url          string = 'https://${appService.properties.defaultHostName}'
