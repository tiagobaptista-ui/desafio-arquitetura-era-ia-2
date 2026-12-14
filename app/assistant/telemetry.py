"""Traces da aplicação, exportados por OTLP/HTTP ao Collector (ADR 0005).

Um span por etapa do /ask (cache, busca, modelo...) e, no span do modelo, os atributos da
convenção semântica GenAI do OpenTelemetry. O conteúdo (mensagens enviadas ao modelo e resposta)
só entra no trace com APP_ENV=development; em qualquer outro ambiente, nenhum conteúdo.
"""

import json
from contextlib import contextmanager
from typing import Iterator

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, SpanKind

from . import config

CAPTURE_CONTENT = config.APP_ENV == "development"
PROVIDER_NAME = "openai"  # o provider simulado fala a API da OpenAI


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def stage(name: str):
    """Span de uma etapa interna (cache.exact, retrieval.search...), filho do span corrente."""
    return tracer.start_as_current_span(name)


@contextmanager
def gen_ai_span(operation: str, model: str) -> Iterator[Span]:
    """Span de chamada ao provider, nomeado como pede a convenção: "{operação} {modelo}"."""
    with tracer.start_as_current_span(f"{operation} {model}", kind=SpanKind.CLIENT) as span:
        span.set_attribute("gen_ai.operation.name", operation)
        span.set_attribute("gen_ai.provider.name", PROVIDER_NAME)
        span.set_attribute("gen_ai.request.model", model)
        yield span


def record_chat_response(span: Span, body: dict) -> None:
    usage = body.get("usage") or {}
    details = usage.get("prompt_tokens_details") or {}
    span.set_attribute("gen_ai.response.model", body.get("model", ""))
    span.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens", 0))
    span.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens", 0))
    span.set_attribute("gen_ai.usage.cache_read.input_tokens", details.get("cached_tokens", 0))
    reasons = [c.get("finish_reason") for c in body.get("choices", []) if c.get("finish_reason")]
    if reasons:
        span.set_attribute("gen_ai.response.finish_reasons", reasons)


def record_chat_content(span: Span, messages: list[dict], output: str) -> None:
    """Mensagens enviadas e resposta, no formato da convenção; só em development."""
    if not CAPTURE_CONTENT:
        return
    sent = [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages]
    received = [{"role": "assistant", "parts": [{"type": "text", "content": output}]}]
    span.set_attribute("gen_ai.input.messages", json.dumps(sent, ensure_ascii=False))
    span.set_attribute("gen_ai.output.messages", json.dumps(received, ensure_ascii=False))
