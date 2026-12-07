"""O único componente que fala com o provider. Cada chamada vira um span nas GenAI semantic conventions."""

import json

import httpx
from opentelemetry.trace import SpanKind

from . import config, telemetry

_client = httpx.Client(
    base_url=config.PROVIDER_BASE_URL,
    headers={"Authorization": f"Bearer {config.PROVIDER_API_KEY}"},
    timeout=20.0,
)

PROVIDER_NAME = "openai"  # formato da API; gen_ai.provider.name (e o antigo gen_ai.system)


def _genai_span(operation: str, model: str):
    """Nome do span pela convenção: '{gen_ai.operation.name} {gen_ai.request.model}'."""
    return telemetry.tracer.start_as_current_span(f"{operation} {model}", kind=SpanKind.CLIENT)


def chat(messages: list[dict]) -> tuple[str, dict]:
    """Devolve o texto gerado e o objeto usage do provider."""
    with _genai_span("chat", config.CHAT_MODEL) as span:
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.provider.name", PROVIDER_NAME)
        span.set_attribute("gen_ai.system", PROVIDER_NAME)
        span.set_attribute("gen_ai.request.model", config.CHAT_MODEL)
        telemetry.capture(span, "gen_ai.input.messages", json.dumps(
            [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages],
            ensure_ascii=False))

        response = _client.post("/chat/completions", json={"model": config.CHAT_MODEL, "messages": messages})
        response.raise_for_status()
        body = response.json()
        usage = body.get("usage", {})
        choice = body["choices"][0]
        text = choice["message"]["content"]

        span.set_attribute("gen_ai.response.id", body.get("id", ""))
        span.set_attribute("gen_ai.response.model", body.get("model", ""))
        span.set_attribute("gen_ai.response.finish_reasons", [choice.get("finish_reason") or ""])
        span.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens", 0))
        span.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens", 0))
        span.set_attribute("gen_ai.usage.cache_read.input_tokens",
                           (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
        telemetry.capture(span, "gen_ai.output.messages", json.dumps(
            [{"role": "assistant", "parts": [{"type": "text", "content": text}]}], ensure_ascii=False))
        return text, usage


def embed(texts: list[str]) -> list[list[float]]:
    with _genai_span("embeddings", config.EMBEDDING_MODEL) as span:
        span.set_attribute("gen_ai.operation.name", "embeddings")
        span.set_attribute("gen_ai.provider.name", PROVIDER_NAME)
        span.set_attribute("gen_ai.system", PROVIDER_NAME)
        span.set_attribute("gen_ai.request.model", config.EMBEDDING_MODEL)
        response = _client.post("/embeddings", json={"model": config.EMBEDDING_MODEL, "input": texts})
        response.raise_for_status()
        body = response.json()
        span.set_attribute("gen_ai.usage.input_tokens", (body.get("usage") or {}).get("prompt_tokens", 0))
        data = sorted(body["data"], key=lambda item: item["index"])
        return [item["embedding"] for item in data]
