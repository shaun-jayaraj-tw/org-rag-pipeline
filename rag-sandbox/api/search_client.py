import os
from azure.core.credentials import AzureKeyCredential
from azure.search.documents import SearchClient
from azure.search.documents.models import VectorizedQuery


def query(vector: list[float], top_k: int = 5) -> list[dict]:
    # Uses an API key — no RBAC role assignment required.
    # A Contributor can retrieve this via: az search admin-key show
    client = SearchClient(
        endpoint=os.environ["SEARCH_ENDPOINT"],
        index_name=os.environ.get("SEARCH_INDEX_NAME", "documents"),
        credential=AzureKeyCredential(os.environ["SEARCH_API_KEY"]),
    )

    vector_query = VectorizedQuery(
        vector=vector,
        k_nearest_neighbors=top_k,
        fields="contentVector",
    )

    results = client.search(
        search_text=None,
        vector_queries=[vector_query],
        select=["id", "fileName", "chunkIndex", "content", "sourceUrl"],
    )

    return [
        {
            "id": r["id"],
            "fileName": r["fileName"],
            "chunkIndex": r["chunkIndex"],
            "content": r["content"],
            "sourceUrl": r.get("sourceUrl", ""),
        }
        for r in results
    ]
