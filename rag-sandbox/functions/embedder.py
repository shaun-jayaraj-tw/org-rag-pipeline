import os
from openai import AzureOpenAI


def _get_client() -> AzureOpenAI:
    # Uses an API key — no RBAC role assignment required.
    # A Contributor can retrieve this via: az cognitiveservices account keys list
    return AzureOpenAI(
        azure_endpoint=os.environ["OPENAI_ENDPOINT"],
        api_key=os.environ["OPENAI_API_KEY"],
        api_version="2024-02-01",
    )


def embed(text: str) -> list[float]:
    client = _get_client()
    deployment = os.environ["OPENAI_EMBEDDING_DEPLOYMENT"]
    response = client.embeddings.create(input=text, model=deployment)
    return response.data[0].embedding
