"""
Infrastructure health-check module.

Called by the /api/health route in function_app.py.
Runs 7 independent checks against every infrastructure component the Function App
and App Service depend on, cleans up after itself, and returns a single structured
report so you can tell at a glance what is working and what is not.

Checks performed:
  1. blob_read        — list blobs in the input-files container
  2. blob_write       — write a probe file to raw-files, then delete it
  3. openai_embed     — call text-embedding-3-small and get a 1536-dim vector
  4. search_write     — create/ensure the index exists, index a probe document
  5. search_read      — run a kNN query with the probe vector, expect ≥1 result
  6. search_cleanup   — delete the probe document from the index
  7. appservice_health — HTTP GET the App Service /health endpoint
  8. appservice_chat  — HTTP POST /chat with a real question (LLM + vector search)
"""

import logging
import os
import time
import urllib.request
import urllib.error
import json as _json
from datetime import datetime, timezone
from typing import Any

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

from blob_client import BlobSourceClient
from embedder import embed

# ── Constants ──────────────────────────────────────────────────────────────────

_PROBE_BLOB     = "health-check/probe.txt"
_PROBE_TEXT     = "Health check probe: the Greenland shark can live over 400 years."
_PROBE_DOC_ID   = "healthcheck_probe_001"
_PROBE_BLOB_CONTENT = b"infrastructure health check probe file - safe to delete"


# ── Helpers ────────────────────────────────────────────────────────────────────

def _ok(detail: str) -> dict:
    return {"status": "ok", "detail": detail}


def _fail(detail: str) -> dict:
    return {"status": "fail", "detail": detail}


def _search_client() -> SearchClient:
    return SearchClient(
        endpoint=os.environ["SEARCH_ENDPOINT"],
        index_name=os.environ.get("SEARCH_INDEX_NAME", "documents"),
        credential=AzureKeyCredential(os.environ["SEARCH_API_KEY"]),
    )


def _index_client() -> SearchIndexClient:
    return SearchIndexClient(
        endpoint=os.environ["SEARCH_ENDPOINT"],
        credential=AzureKeyCredential(os.environ["SEARCH_API_KEY"]),
    )


def _ensure_index() -> None:
    """Create the documents index if it doesn't already exist."""
    index_name = os.environ.get("SEARCH_INDEX_NAME", "documents")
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
        SimpleField(name="ingestedAt", type=SearchFieldDataType.DateTimeOffset,
                    filterable=True, sortable=True),
    ]
    vector_search = VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name="hnsw-config")],
        profiles=[VectorSearchProfile(name="hnsw-profile",
                                      algorithm_configuration_name="hnsw-config")],
    )
    _index_client().create_or_update_index(
        SearchIndex(name=index_name, fields=fields, vector_search=vector_search)
    )


def _http_get(url: str, headers: dict | None = None, timeout: int = 10) -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, str(e.reason)
    except Exception as e:
        return 0, str(e)


def _http_post_json(url: str, payload: dict,
                    headers: dict | None = None, timeout: int = 30) -> tuple[int, str]:
    body = _json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        **(headers or {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, str(e.reason)
    except Exception as e:
        return 0, str(e)


# ── Individual checks ──────────────────────────────────────────────────────────

def check_blob_read(bc: BlobSourceClient) -> dict:
    """List blobs in the input-files container."""
    try:
        files = bc.list_files()
        return _ok(f"Listed {len(files)} file(s) in input-files container.")
    except Exception as exc:
        logging.exception("health: blob_read failed")
        return _fail(f"Could not list blobs: {type(exc).__name__}")


def check_blob_write(bc: BlobSourceClient) -> dict:
    """Write a probe file to raw-files then delete it."""
    try:
        bc.upload_file("raw-files", _PROBE_BLOB, _PROBE_BLOB_CONTENT)
        # Verify it exists by downloading it back
        blob = bc.service.get_blob_client("raw-files", _PROBE_BLOB)
        blob.download_blob().readall()
        # Clean up
        blob.delete_blob()
        return _ok(f"Wrote and deleted probe file '{_PROBE_BLOB}' in raw-files.")
    except Exception as exc:
        logging.exception("health: blob_write failed")
        return _fail(f"Blob write/delete failed: {type(exc).__name__}")


def check_openai_embed() -> tuple[dict, list[float] | None]:
    """Embed the probe sentence. Returns (check_result, vector_or_None)."""
    try:
        vector = embed(_PROBE_TEXT)
        if len(vector) != 1536:
            return _fail(f"Expected 1536 dims, got {len(vector)}"), None
        return _ok(f"Embedded probe text → {len(vector)}-dim vector."), vector
    except Exception as exc:
        logging.exception("health: openai_embed failed")
        return _fail(f"Embedding call failed: {type(exc).__name__}"), None


def check_search_write(vector: list[float]) -> dict:
    """Index a probe document into the vector DB."""
    try:
        _ensure_index()
        sc = _search_client()
        probe_doc = {
            "id": _PROBE_DOC_ID,
            "fileName": "health-check",
            "chunkIndex": 0,
            "content": _PROBE_TEXT,
            "contentVector": vector,
            "sourceUrl": "https://health-check",
            "ingestedAt": datetime.now(timezone.utc).isoformat(),
        }
        result = sc.upload_documents(documents=[probe_doc])
        if not result[0].succeeded:
            return _fail(f"Index upload returned succeeded=False: {result[0].key}")
        return _ok(f"Indexed probe document id='{_PROBE_DOC_ID}'.")
    except Exception as exc:
        logging.exception("health: search_write failed")
        return _fail(f"Search write failed: {type(exc).__name__}")


def check_search_read(vector: list[float]) -> dict:
    """Run a kNN query with the probe vector and expect at least one result."""
    try:
        from azure.search.documents.models import VectorizedQuery
        sc = _search_client()
        # Small delay so the newly indexed doc is searchable
        time.sleep(2)
        results = list(sc.search(
            search_text=None,
            vector_queries=[VectorizedQuery(vector=vector, k_nearest_neighbors=3,
                                            fields="contentVector")],
            select=["id", "content"],
        ))
        if not results:
            return _fail("kNN query returned 0 results — index may be empty.")
        top = results[0]
        return _ok(f"kNN search returned {len(results)} result(s). Top id='{top['id']}'.")
    except Exception as exc:
        logging.exception("health: search_read failed")
        return _fail(f"Search read failed: {type(exc).__name__}")


def check_search_cleanup() -> dict:
    """Delete the probe document from the index."""
    try:
        sc = _search_client()
        sc.delete_documents(documents=[{"id": _PROBE_DOC_ID}])
        return _ok(f"Deleted probe document id='{_PROBE_DOC_ID}' from index.")
    except Exception as exc:
        logging.exception("health: search_cleanup failed")
        return _fail(f"Search cleanup failed: {type(exc).__name__}")


def check_appservice_health(base_url: str) -> dict:
    """HTTP GET /health on the App Service."""
    url = base_url.rstrip("/") + "/health"
    try:
        status, body = _http_get(url, timeout=15)
        if status == 200:
            return _ok(f"GET {url} → HTTP {status}. Body: {body[:80]}")
        return _fail(f"GET {url} → HTTP {status}. Body: {body[:120]}")
    except Exception as exc:
        logging.exception("health: appservice_health failed")
        return _fail(f"HTTP request to App Service failed: {type(exc).__name__}")


def check_appservice_chat(base_url: str, chat_api_key: str) -> dict:
    """POST /chat with a real question — exercises LLM + vector search from App Service."""
    url = base_url.rstrip("/") + "/chat"
    try:
        status, body = _http_post_json(
            url=url,
            payload={"question": "What is this health check testing?", "top_k": 1},
            headers={"X-API-Key": chat_api_key},
            timeout=45,
        )
        if status == 200:
            data = _json.loads(body)
            answer_preview = data.get("answer", "")[:100]
            sources = data.get("sources", [])
            return _ok(
                f"POST {url} → HTTP {status}. "
                f"Got answer ({len(sources)} source(s)): \"{answer_preview}...\""
            )
        return _fail(f"POST {url} → HTTP {status}. Body: {body[:120]}")
    except Exception as exc:
        logging.exception("health: appservice_chat failed")
        return _fail(f"Chat request to App Service failed: {type(exc).__name__}")


# ── Main entry point ───────────────────────────────────────────────────────────

def run_all_checks() -> dict[str, Any]:
    """
    Run all infrastructure checks sequentially.
    Each check is independent — a failure in one does not skip the others
    except where there is a hard data dependency (embed must succeed before
    search_write/search_read can run).

    Returns a dict with:
      overall   : "ok" | "degraded" | "failed"
      duration_ms: total wall time
      checks    : {check_name: {status, detail}} for all 8 checks
    """
    started = time.monotonic()
    checks: dict[str, dict] = {}

    # ── 1. Blob read ───────────────────────────────────────────────────────────
    bc = None
    try:
        bc = BlobSourceClient()
        checks["blob_read"] = check_blob_read(bc)
    except Exception as exc:
        logging.exception("health: BlobSourceClient init failed")
        checks["blob_read"] = _fail(f"Could not connect to Blob Storage: {type(exc).__name__}")

    # ── 2. Blob write ──────────────────────────────────────────────────────────
    if bc:
        checks["blob_write"] = check_blob_write(bc)
    else:
        checks["blob_write"] = _fail("Skipped — Blob Storage connection unavailable.")

    # ── 3. OpenAI embed ────────────────────────────────────────────────────────
    embed_result, probe_vector = check_openai_embed()
    checks["openai_embed"] = embed_result

    # ── 4 & 5. Search write + read (only if embed succeeded) ──────────────────
    if probe_vector:
        checks["search_write"] = check_search_write(probe_vector)
        checks["search_read"]  = check_search_read(probe_vector)
    else:
        skipped = _fail("Skipped — embedding failed so no vector available for search.")
        checks["search_write"] = skipped
        checks["search_read"]  = skipped

    # ── 6. Search cleanup (best-effort, always attempt) ───────────────────────
    checks["search_cleanup"] = check_search_cleanup()

    # ── 7 & 8. App Service checks ──────────────────────────────────────────────
    app_service_url = os.environ.get("APP_SERVICE_URL", "").strip()
    chat_api_key    = os.environ.get("CHAT_API_KEY", "").strip()

    if app_service_url:
        checks["appservice_health"] = check_appservice_health(app_service_url)
        if chat_api_key:
            checks["appservice_chat"] = check_appservice_chat(app_service_url, chat_api_key)
        else:
            checks["appservice_chat"] = _fail(
                "Skipped — CHAT_API_KEY not configured on Function App."
            )
    else:
        checks["appservice_health"] = _fail(
            "Skipped — APP_SERVICE_URL not configured on Function App."
        )
        checks["appservice_chat"] = _fail(
            "Skipped — APP_SERVICE_URL not configured on Function App."
        )

    # ── Overall status ─────────────────────────────────────────────────────────
    statuses = [c["status"] for c in checks.values()]
    if all(s == "ok" for s in statuses):
        overall = "ok"
    elif any(s == "fail" for s in statuses):
        overall = "degraded" if any(s == "ok" for s in statuses) else "failed"
    else:
        overall = "ok"

    duration_ms = round((time.monotonic() - started) * 1000)

    return {
        "overall": overall,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "duration_ms": duration_ms,
        "checks": checks,
    }
