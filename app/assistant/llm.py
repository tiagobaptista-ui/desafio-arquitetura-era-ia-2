import httpx

from . import config, telemetry

_client = httpx.Client(
    base_url=config.PROVIDER_BASE_URL,
    headers={"Authorization": f"Bearer {config.PROVIDER_API_KEY}"},
    timeout=20.0,
    limits=httpx.Limits(keepalive_expiry=config.HTTP_LIMITS_KEEPALIVE_EXPIRY),
)


def chat(messages: list[dict]) -> tuple[str, dict]:
    """Devolve o texto gerado e o objeto usage do provider."""
    with telemetry.gen_ai_span("chat", config.CHAT_MODEL) as span:
        response = _client.post("/chat/completions", json={"model": config.CHAT_MODEL, "messages": messages})
        response.raise_for_status()
        body = response.json()
        text = body["choices"][0]["message"]["content"]
        telemetry.record_chat_response(span, body)
        telemetry.record_chat_content(span, messages, text)
    return text, body.get("usage", {})


def embed(texts: list[str]) -> list[list[float]]:
    with telemetry.gen_ai_span("embeddings", config.EMBEDDING_MODEL) as span:
        response = _client.post("/embeddings", json={"model": config.EMBEDDING_MODEL, "input": texts})
        response.raise_for_status()
        body = response.json()
        span.set_attribute("gen_ai.usage.input_tokens", (body.get("usage") or {}).get("prompt_tokens", 0))
    data = sorted(body["data"], key=lambda item: item["index"])
    return [item["embedding"] for item in data]
