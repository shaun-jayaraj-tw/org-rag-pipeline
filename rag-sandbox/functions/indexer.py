import os
from azure.core.credentials import AzureKeyCredential
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    SearchableField,
    SimpleField,
    VectorSearch,
    VectorSearchProfile,
)


def _credential() -> AzureKeyCredential:
    # Uses an admin API key — no RBAC role assignment required.
    # A Contributor can retrieve this via: az search admin-key show
    return AzureKeyCredential(os.environ["SEARCH_API_KEY"])


def _get_index_client() -> SearchIndexClient:
    return SearchIndexClient(
        endpoint=os.environ["SEARCH_ENDPOINT"],
        credential=_credential(),
    )


def _get_search_client() -> SearchClient:
    return SearchClient(
        endpoint=os.environ["SEARCH_ENDPOINT"],
        index_name=os.environ.get("SEARCH_INDEX_NAME", "documents"),
        credential=_credential(),
    )


def ensure_index_exists() -> None:
    index_name = os.environ.get("SEARCH_INDEX_NAME", "documents")
    client = _get_index_client()

    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True),
        SimpleField(name="fileName", type=SearchFieldDataType.String, filterable=True),
        SimpleField(name="chunkIndex", type=SearchFieldDataType.Int32),
        SearchableField(name="content", type=SearchFieldDataType.String),
        SearchField(
            name="contentVector",
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            vector_search_dimensions=1536,
            vector_search_profile_name="hnsw-profile",
        ),
        SimpleField(name="sourceUrl", type=SearchFieldDataType.String),
        SimpleField(
            name="ingestedAt",
            type=SearchFieldDataType.DateTimeOffset,
            filterable=True,
            sortable=True,
        ),
    ]

    vector_search = VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name="hnsw-config")],
        profiles=[
            VectorSearchProfile(
                name="hnsw-profile", algorithm_configuration_name="hnsw-config"
            )
        ],
    )

    index = SearchIndex(name=index_name, fields=fields, vector_search=vector_search)
    client.create_or_update_index(index)


def upload(docs: list[dict]) -> None:
    ensure_index_exists()
    client = _get_search_client()
    client.upload_documents(documents=docs)
