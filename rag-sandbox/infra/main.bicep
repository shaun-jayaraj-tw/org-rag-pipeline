// ── Parameters ────────────────────────────────────────────────────────────────

@description('Azure region for all shared services (OpenAI, Search, Key Vault, Storage)')
param location string = 'uksouth'

@description('Environment label used in resource names')
param environmentName string = 'sandbox'

@description('Azure OpenAI embedding model deployment name')
param openAiEmbeddingModel string = 'text-embedding-3-small'

@description('Azure OpenAI chat model deployment name')
param openAiChatModel string = 'gpt-4o'

@description('Azure region for compute resources (Function App, App Service). Defaults to location.')
param computeLocation string = location

@description('''Object ID of the person running this deployment.
Used to seed the Key Vault access policy so secrets can be written during deployment.
Get it with: az ad signed-in-user show --query id -o tsv''')
param deployerObjectId string

// ── Naming ────────────────────────────────────────────────────────────────────
// All resource names are derived from the resource group ID so they are unique
// and deterministic — re-running the deployment produces the same names.

var suffix             = take(uniqueString(resourceGroup().id), 6)
var storageAccountName = 'ragstor${suffix}'
var keyVaultName       = 'rag-kv-${suffix}'
var openAiName         = 'rag-openai-${suffix}'
var searchName         = 'rag-search-${suffix}'
var functionAppName    = 'rag-func-${suffix}'
var appServiceName     = 'rag-api-${suffix}'
var appServicePlanName = 'rag-plan-${suffix}'
var appInsightsName    = 'rag-appi-${suffix}'
var logAnalyticsName   = 'rag-law-${suffix}'

// ── Layer 1: Shared services ──────────────────────────────────────────────────
// These have no dependencies on each other and are deployed in parallel.

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: {
    location: location
    logAnalyticsName: logAnalyticsName
    appInsightsName: appInsightsName
  }
}

module storage 'modules/storage.bicep' = {
  name: 'storage'
  params: {
    location: location
    storageAccountName: storageAccountName
  }
}

module openAi 'modules/openai.bicep' = {
  name: 'openai'
  params: {
    location: location
    openAiName: openAiName
    embeddingModelName: openAiEmbeddingModel
    chatModelName: openAiChatModel
  }
}

module search 'modules/search.bicep' = {
  name: 'search'
  params: {
    location: location
    searchName: searchName
  }
}

// Key Vault uses access-policy mode (enableRbacAuthorization: false).
// A Contributor can manage access policies via az keyvault set-policy.
// A Contributor cannot do az role assignment create (Owner-only).
module keyVault 'modules/keyvault.bicep' = {
  name: 'keyvault'
  params: {
    location: location
    keyVaultName: keyVaultName
    deployerObjectId: deployerObjectId
  }
}

// ── Layer 2: Store API keys as Key Vault secrets ──────────────────────────────
// listKeys / listAdminKeys are ARM control-plane reads — Contributor can call them.
// Secrets are referenced by apps via @Microsoft.KeyVault(...) in app settings.

var storageAccountKey       = listKeys(storage.outputs.storageAccountId, '2023-01-01').keys[0].value
var storageConnectionString = 'DefaultEndpointsProtocol=https;AccountName=${storageAccountName};AccountKey=${storageAccountKey};EndpointSuffix=core.windows.net'
var openAiApiKey            = listKeys(openAi.outputs.openAiId, '2023-10-01-preview').key1
var searchAdminKey          = listAdminKeys(search.outputs.searchId, '2023-11-01').primaryKey

@description('''A random secret that callers must supply in the X-API-Key header to use /chat.
Generate with: python3 -c "import secrets; print(secrets.token_urlsafe(32))"''')
param chatApiKey string

resource secretOpenAi 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  name: '${keyVaultName}/openai-api-key'
  properties: {
    value: openAiApiKey
    attributes: { enabled: true }
  }
  dependsOn: [keyVault]
}

resource secretSearch 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  name: '${keyVaultName}/search-api-key'
  properties: {
    value: searchAdminKey
    attributes: { enabled: true }
  }
  dependsOn: [keyVault]
}

resource secretStorage 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  name: '${keyVaultName}/storage-connection-string'
  properties: {
    value: storageConnectionString
    attributes: { enabled: true }
  }
  dependsOn: [keyVault]
}

resource secretChatApiKey 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  name: '${keyVaultName}/chat-api-key'
  properties: {
    value: chatApiKey
    attributes: { enabled: true }
  }
  dependsOn: [keyVault]
}

// ── Layer 3: Compute apps with Key Vault references in app settings ───────────
// Apps must be created after secrets exist so KV references resolve on first start.

module functionApp 'modules/functionapp.bicep' = {
  name: 'functionapp'
  params: {
    location: computeLocation
    functionAppName: functionAppName
    storageAccountName: storageAccountName
    openAiEndpoint: openAi.outputs.endpoint
    openAiEmbeddingDeployment: openAiEmbeddingModel
    searchEndpoint: search.outputs.endpoint
    appInsightsConnectionString: monitoring.outputs.appInsightsConnectionString
    keyVaultName: keyVaultName
    appServiceUrl: appService.outputs.url   // needed by /api/health to call App Service
  }
  dependsOn: [secretOpenAi, secretSearch, secretStorage, secretChatApiKey]
}

module appService 'modules/appservice.bicep' = {
  name: 'appservice'
  params: {
    location: computeLocation
    appServiceName: appServiceName
    appServicePlanName: appServicePlanName
    openAiEndpoint: openAi.outputs.endpoint
    openAiChatDeployment: openAiChatModel
    openAiEmbeddingDeployment: openAiEmbeddingModel
    searchEndpoint: search.outputs.endpoint
    appInsightsConnectionString: monitoring.outputs.appInsightsConnectionString
    keyVaultName: keyVaultName
  }
  dependsOn: [secretOpenAi, secretSearch, secretChatApiKey]
}

// ── Layer 4: Grant apps read access to Key Vault secrets ──────────────────────
// accessPolicies with action "add" merges without removing existing policies.
// This writes to the vault resource property — Contributor can do this.
// No role assignment (Microsoft.Authorization/*/Write) is needed.

resource appAccessPolicies 'Microsoft.KeyVault/vaults/accessPolicies@2023-07-01' = {
  name: '${keyVaultName}/add'
  properties: {
    accessPolicies: [
      {
        tenantId: subscription().tenantId
        objectId: functionApp.outputs.principalId
        permissions: { secrets: ['get', 'list'] }
      }
      {
        tenantId: subscription().tenantId
        objectId: appService.outputs.principalId
        permissions: { secrets: ['get', 'list'] }
      }
    ]
  }
}

// ── Outputs ───────────────────────────────────────────────────────────────────

output functionAppName    string = functionAppName
output functionAppUrl     string = 'https://${functionAppName}.azurewebsites.net'
output appServiceUrl      string = appService.outputs.url
output openAiEndpoint     string = openAi.outputs.endpoint
output searchEndpoint     string = search.outputs.endpoint
output keyVaultName       string = keyVaultName
output storageAccountName string = storageAccountName
