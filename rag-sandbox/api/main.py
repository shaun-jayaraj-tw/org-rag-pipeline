import os
import secrets

from fastapi import FastAPI, HTTPException, Security
from fastapi.security import APIKeyHeader
from pydantic import BaseModel

from rag import answer_question

app = FastAPI(
    title="RAG Chat API",
    # Hide schema endpoints in production to avoid leaking route/model info
    docs_url="/docs" if os.environ.get("ENVIRONMENT") != "production" else None,
    redoc_url=None,
)

# ── Authentication ─────────────────────────────────────────────────────────────
# Callers must supply: X-API-Key: <value of CHAT_API_KEY env var>
# Set CHAT_API_KEY as an app setting (store the value in Key Vault).
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _verify_api_key(key: str = Security(api_key_header)) -> str:
    expected = os.environ.get("CHAT_API_KEY", "")
    if not expected:
        raise HTTPException(status_code=500, detail="Server misconfiguration: CHAT_API_KEY not set.")
    if not key or not secrets.compare_digest(key, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")
    return key


# ── Models ─────────────────────────────────────────────────────────────────────

class Question(BaseModel):
    question: str
    top_k: int = 5


# ── Routes ─────────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/chat")
def chat(q: Question, _: str = Security(_verify_api_key)):
    answer, sources = answer_question(q.question, top_k=q.top_k)
    return {"answer": answer, "sources": sources}
