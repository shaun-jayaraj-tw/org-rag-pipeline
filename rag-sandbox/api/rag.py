import os
from openai import AzureOpenAI
from search_client import query as search_query


def _get_openai_client() -> AzureOpenAI:
    # Uses an API key — no RBAC role assignment required.
    # A Contributor can retrieve this via: az cognitiveservices account keys list
    return AzureOpenAI(
        azure_endpoint=os.environ["OPENAI_ENDPOINT"],
        api_key=os.environ["OPENAI_API_KEY"],
        api_version="2024-02-01",
    )


def _embed_question(client: AzureOpenAI, question: str) -> list[float]:
    deployment = os.environ["OPENAI_EMBEDDING_DEPLOYMENT"]
    response = client.embeddings.create(input=question, model=deployment)
    return response.data[0].embedding


def _build_prompt(question: str, chunks: list[dict]) -> list[dict]:
    context = "\n\n---\n\n".join(
        f"[{c['fileName']} chunk {c['chunkIndex']}]\n{c['content']}" for c in chunks
    )
    return [
        {
            "role": "system",
            "content": (
                "You are a helpful assistant. Answer the user's question using only "
                "the context provided below. If the answer is not in the context, "
                "say you don't know.\n\nContext:\n" + context
            ),
        },
        {"role": "user", "content": question},
    ]


def answer_question(question: str, top_k: int = 5) -> tuple[str, list[dict]]:
    client = _get_openai_client()

    question_vector = _embed_question(client, question)
    chunks = search_query(question_vector, top_k=top_k)

    messages = _build_prompt(question, chunks)
    chat_deployment = os.environ["OPENAI_CHAT_DEPLOYMENT"]
    response = client.chat.completions.create(model=chat_deployment, messages=messages)

    answer = response.choices[0].message.content
    sources = [
        {"fileName": c["fileName"], "chunkIndex": c["chunkIndex"]} for c in chunks
    ]
    return answer, sources
