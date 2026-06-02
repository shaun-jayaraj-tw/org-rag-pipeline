@description('Azure region for the Search service')
param location string

@description('Name of the Azure AI Search service')
param searchName string

// Default auth for Search is apiKeyOnly — no identity or RBAC needed.
// The Function App and App Service authenticate using the admin key
// stored as a Key Vault secret.
resource search 'Microsoft.Search/searchServices@2023-11-01' = {
  name: searchName
  location: location
  sku: {
    name: 'basic'
  }
  properties: {
    replicaCount: 1
    partitionCount: 1
    publicNetworkAccess: 'enabled'
  }
}

output searchId  string = search.id
output endpoint  string = 'https://${search.name}.search.windows.net'
