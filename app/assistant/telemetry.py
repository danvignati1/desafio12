"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (ADR 0005).

A aplicação decide o que capturar: conteúdo (pergunta, mensagens enviadas ao modelo, resposta) só
quando `config.CAPTURE_CONTENT` (APP_ENV=development). O Collector é a última barreira: redige CPF e
salário de qualquer atributo antes de exportar para o Jaeger.
"""

import json

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def capture(span: trace.Span, key: str, value: str) -> None:
    """Grava um atributo de conteúdo só no ambiente que permite captura."""
    if config.CAPTURE_CONTENT:
        span.set_attribute(key, value)


def capture_messages(span: trace.Span, key: str, messages: list[dict]) -> None:
    """Mensagens no formato das GenAI semantic conventions (gen_ai.input.messages / gen_ai.output.messages)."""
    if config.CAPTURE_CONTENT:
        payload = [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages]
        span.set_attribute(key, json.dumps(payload, ensure_ascii=False))
