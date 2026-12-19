"""
Probe: sends two LLM spans to Galileo over OTLP to check semantic convention support.
  1. gen-ai-semconv-span   : OpenTelemetry GenAI conventions (gen_ai.*)
  2. openinference-span    : OpenInference conventions (llm.*, openinference.span.kind)
Compare both in the Galileo UI to see which attributes map to model, tokens and settings.
"""
import os
import sys

from dotenv import load_dotenv

load_dotenv(".env", override=True)

from opentelemetry import trace  # noqa: E402
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter  # noqa: E402
from opentelemetry.sdk.resources import Resource  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402

# Check the OTLP endpoint in the Galileo docs for your deployment and override if needed.
ENDPOINT = os.getenv("GALILEO_OTLP_ENDPOINT",
                     "https://api.multitenant.galileocloud.io/otel/traces")
API_KEY = os.getenv("GALILEO_API_KEY")
PROJECT = os.getenv("GALILEO_PROJECT")
STREAM = os.getenv("GALILEO_SEMCONV_STREAM", os.getenv("GALILEO_PROCUREMENT_DEV_STREAM"))


def main() -> int:
    if not all([API_KEY, PROJECT, STREAM]):
        print("ERROR: GALILEO_API_KEY, GALILEO_PROJECT or stream name missing in .env")
        return 1

    exporter = OTLPSpanExporter(
        endpoint=ENDPOINT,
        headers={"Galileo-API-Key": API_KEY, "project": PROJECT, "logstream": STREAM},
    )
    provider = TracerProvider(resource=Resource.create({"service.name": "semconv-probe"}))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("semconv-probe")

    with tracer.start_as_current_span("gen-ai-semconv-span") as span:
        span.set_attributes({
            "gen_ai.operation.name": "chat",
            "gen_ai.system": "gcp.gemini",
            "gen_ai.request.model": "gemini-2.5-flash",
            "gen_ai.request.temperature": 0.2,
            "gen_ai.request.max_tokens": 256,
            "gen_ai.response.model": "gemini-2.5-flash",
            "gen_ai.response.id": "probe-001",
            "gen_ai.response.finish_reasons": ["stop"],
            "gen_ai.usage.input_tokens": 42,
            "gen_ai.usage.output_tokens": 7,
        })

    with tracer.start_as_current_span("openinference-span") as span:
        span.set_attributes({
            "openinference.span.kind": "LLM",
            "llm.model_name": "gemini-2.5-flash",
            "llm.invocation_parameters": '{"temperature": 0.2, "max_tokens": 256}',
            "llm.token_count.prompt": 42,
            "llm.token_count.completion": 7,
            "llm.token_count.total": 49,
            "input.value": "ping",
            "output.value": "pong",
        })

    provider.force_flush()
    provider.shutdown()
    print(f"Sent 2 spans -> {PROJECT}/{STREAM} via {ENDPOINT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())