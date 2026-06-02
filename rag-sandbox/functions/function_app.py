import hashlib
import json
import logging
import os
from datetime import datetime, timezone

import azure.functions as func

from blob_client import BlobSourceClient
from chunker import chunk
from embedder import embed
from health_check import run_all_checks
from indexer import upload

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)


def _extract_text(file_name: str, data: bytes) -> str:
    ext = os.path.splitext(file_name)[1].lower()

    if ext in (".txt", ".md"):
        return data.decode("utf-8")

    if ext == ".pdf":
        import io
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)

    if ext == ".docx":
        import io
        from docx import Document
        doc = Document(io.BytesIO(data))
        return "\n".join(p.text for p in doc.paragraphs)

    raise ValueError(f"Unsupported file type: {ext}")


@app.route(route="health", methods=["GET", "POST"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    """
    Infrastructure health-check endpoint.

    Runs 8 checks against every component the pipeline depends on:
      1. blob_read        — list files in input-files container
      2. blob_write       — write + delete a probe file in raw-files
      3. openai_embed     — generate a 1536-dim embedding via Azure OpenAI
      4. search_write     — index a probe document into the vector DB
      5. search_read      — kNN query with the probe vector, expect ≥1 result
      6. search_cleanup   — delete the probe document
      7. appservice_health — GET /health on the Chat API App Service
      8. appservice_chat  — POST /chat with a real question (LLM + vector search)

    Returns HTTP 200 with overall="ok" if all pass,
            HTTP 207 (Multi-Status) with overall="degraded" if some fail,
            HTTP 503 if all critical checks fail.
    """
    logging.info("Health check triggered")
    report = run_all_checks()

    if report["overall"] == "ok":
        status_code = 200
    elif report["overall"] == "degraded":
        status_code = 207
    else:
        status_code = 503

    return func.HttpResponse(
        json.dumps(report, indent=2),
        mimetype="application/json",
        status_code=status_code,
    )


@app.route(route="ingest", methods=["POST"])
def ingest(req: func.HttpRequest) -> func.HttpResponse:
    blob_client = BlobSourceClient()

    try:
        body = req.get_json()
    except ValueError:
        body = {}

    file_name = body.get("fileName")
    file_names = [file_name] if file_name else blob_client.list_files()

    if not file_names:
        return func.HttpResponse("No files found in input-files container.", status_code=404)

    results = []
    for name in file_names:
        try:
            data = blob_client.download_file(name)

            # Audit copy
            blob_client.upload_file("raw-files", name, data)

            text = _extract_text(name, data)
            chunks = chunk(text, chunk_size=500, overlap=50)

            file_id = hashlib.md5(name.encode()).hexdigest()[:8]
            source_url = blob_client.get_blob_url(name)
            ingested_at = datetime.now(timezone.utc).isoformat()

            docs = []
            for idx, chunk_text in enumerate(chunks):
                docs.append({
                    "id": f"{file_id}_{idx}",
                    "fileName": name,
                    "chunkIndex": idx,
                    "content": chunk_text,
                    "contentVector": embed(chunk_text),
                    "sourceUrl": source_url,
                    "ingestedAt": ingested_at,
                })

            upload(docs)

            # Save a debug copy without vectors (vectors are large and sensitive)
            chunks_blob_name = name + ".chunks.json"
            debug_docs = [{k: v for k, v in d.items() if k != "contentVector"} for d in docs]
            blob_client.upload_file("raw-files", chunks_blob_name, json.dumps(debug_docs, indent=2).encode("utf-8"))
            logging.info("Ingested %s → %d chunks", name, len(docs))

            # Do not expose internal blob paths or document content in the response
            results.append({"file": name, "chunks": len(docs), "status": "ok"})

        except Exception as exc:
            logging.exception("Failed to ingest %s", name)
            # Return a generic message — full error is logged server-side only
            results.append({"file": name, "status": "error", "error": "Ingestion failed. Check server logs for details."})

    return func.HttpResponse(
        json.dumps(results),
        mimetype="application/json",
        status_code=200,
    )
