# Get the function key
FUNC_KEY=$(az functionapp keys list \
  --name "<your-function-app>" \
  --resource-group rag-sandbox-rg \
  --query "functionKeys.default" -o tsv)

# Run all checks (GET or POST both work)
curl "https://<your-function-app>.azurewebsites.net/api/health?code=$FUNC_KEY"
