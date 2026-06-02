@description('Azure region for the Key Vault')
param location string

@description('Name of the Key Vault resource')
param keyVaultName string

@description('''Object ID of the deploying user/service principal.
Grants set/delete/get/list on secrets so this deployment can write the API keys.
Get it with: az ad signed-in-user show --query id -o tsv''')
param deployerObjectId string

// Access-policy mode (enableRbacAuthorization: false) lets a Contributor manage
// policies via az keyvault set-policy. RBAC mode requires Owner to assign roles.
resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: keyVaultName
  location: location
  properties: {
    sku: {
      family: 'A'
      name: 'standard'
    }
    tenantId: subscription().tenantId
    enableRbacAuthorization: false        // Access policies, not RBAC — Contributor-safe
    enableSoftDelete: true
    softDeleteRetentionInDays: 7          // Short retention for sandbox — easier to clean up
    enablePurgeProtection: false          // Disabled so the vault can be deleted in sandbox
    accessPolicies: [
      {
        // Deployer gets full secret management rights so Bicep can write secrets
        tenantId: subscription().tenantId
        objectId: deployerObjectId
        permissions: {
          secrets: ['get', 'list', 'set', 'delete', 'recover', 'backup', 'restore']
        }
      }
    ]
  }
}

output keyVaultId   string = keyVault.id
output keyVaultUri  string = keyVault.properties.vaultUri
output keyVaultName string = keyVault.name
