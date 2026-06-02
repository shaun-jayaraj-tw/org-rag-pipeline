@description('Azure region for Azure OpenAI')
param location string

@description('Name of the Azure OpenAI account')
param openAiName string

@description('Embedding model deployment name')
param embeddingModelName string

@description('Chat model deployment name')
param chatModelName string

resource openAi 'Microsoft.CognitiveServices/accounts@2023-10-01-preview' = {
  name: openAiName
  location: location
  kind: 'OpenAI'
  sku: {
    name: 'S0'
  }
  properties: {
    publicNetworkAccess: 'Enabled'
    customSubDomainName: openAiName
  }
}

resource embeddingDeployment 'Microsoft.CognitiveServices/accounts/deployments@2023-10-01-preview' = {
  parent: openAi
  name: embeddingModelName
  sku: {
    name: 'GlobalStandard'
    capacity: 30
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: embeddingModelName
    }
  }
}

// Chat model must be deployed after embedding to avoid capacity conflicts
resource chatDeployment 'Microsoft.CognitiveServices/accounts/deployments@2023-10-01-preview' = {
  parent: openAi
  name: chatModelName
  sku: {
    name: 'GlobalStandard'
    capacity: 10
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: chatModelName
    }
  }
  dependsOn: [embeddingDeployment]
}

output endpoint  string = openAi.properties.endpoint
output openAiId  string = openAi.id
