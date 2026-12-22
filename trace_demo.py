"""Export a compact, sanitized view of local OpenTelemetry spans as JSON."""

import json

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_ON


def demo():
    exporter = InMemorySpanExporter()
    provider = TracerProvider(sampler=ALWAYS_ON)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    from replay import replay

    for variant in ("baseline", "retry"):
        data = replay("lost-ack", "Please refund R104.", variant)
        spans = sorted(exporter.get_finished_spans(), key=lambda s: s.start_time)
        ids = {s.context.span_id: i for i, s in enumerate(spans)}
        view = [
            {
                "id": ids[s.context.span_id],
                "parent": ids.get(s.parent.span_id) if s.parent else None,
                "name": s.name,
                "status": s.status.status_code.name,
                **{k: v for k, v in s.attributes.items() if k.startswith("refund.")},
            }
            for s in spans
        ]
        print(json.dumps({"variant": variant, "writes": data["writes"], "spans": view}))
        exporter.clear()


if __name__ == "__main__":
    demo()
