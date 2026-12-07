"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (nunca direto para o backend).

Política (docs/adr/0005):
- um span por etapa do /ask (cache, embedding, hr, busca, chamada ao modelo, verificação da saída, gravação);
- a chamada ao modelo segue as GenAI semantic conventions (gen_ai.*);
- conteúdo (pergunta, mensagens enviadas ao modelo, resposta) só entra no trace quando config.CAPTURE_CONTENT,
  que é decidido pelo ambiente (APP_ENV=development);
- CPF e salário são redigidos no Collector (otel/collector.yaml), em qualquer ambiente.
"""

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


def capture(span: trace.Span, key: str, value: str) -> None:
    """Grava conteúdo no span só quando o ambiente permite. O único ponto de decisão da aplicação."""
    if config.CAPTURE_CONTENT:
        span.set_attribute(key, value)


def trace_id_hex(span: trace.Span) -> str:
    return format(span.get_span_context().trace_id, "032x")


tracer = trace.get_tracer("assistant")
