#!/usr/bin/env bash
set -euo pipefail

RESOURCE_GROUP="rag-sandbox-rg"

echo "WARNING: This will delete all resources in '$RESOURCE_GROUP'."
read -r -p "Type the resource group name to confirm: " CONFIRM

if [ "$CONFIRM" != "$RESOURCE_GROUP" ]; then
  echo "Aborted."
  exit 1
fi

echo "==> Deleting resource group: $RESOURCE_GROUP"
az group delete --name "$RESOURCE_GROUP" --yes --no-wait

echo "==> Deletion initiated (runs in background)."
echo ""
echo "Note: Key Vault will remain soft-deleted for 7 days."
echo "To purge it immediately and free the name for reuse:"
echo "  az keyvault list-deleted --query '[].name' -o tsv"
echo "  az keyvault purge --name <name>"
