from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from urllib.parse import ParseResult, urlparse

import rfc8785
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.semconv.attributes import server_attributes
from opentelemetry.trace import Span, Status, StatusCode, Tracer

from grudgekeep.core.client import Client
from grudgekeep.core.types import CheckRequest, CheckResult, Receipt
from grudgekeep.incidents.minimize import minimize_claims

SCHEMA_URL = "https://opentelemetry.io/schemas/1.44.0"
SPAN_NAME = "medverify.check"
SERVICE_NAME = "grudgekeep"
OTLP_TIMEOUT_S = 3
CLAIMS_ATTR = "grudgekeep.claims"
CLAIMS_SHA_ATTR = "grudgekeep.claims_sha256"


class JsonlSpanExporter(SpanExporter):
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        rows = [json.dumps(span_record(s), sort_keys=True) for s in spans]
        with self._lock, self.path.open("a") as out:
            for row in rows:
                out.write(row + "\n")
        return SpanExportResult.SUCCESS


def span_record(span: ReadableSpan) -> dict:
    context = span.get_span_context()
    return {
        "name": span.name,
        "trace_id": format(context.trace_id, "032x"),
        "span_id": format(context.span_id, "016x"),
        "start_ns": span.start_time,
        "end_ns": span.end_time,
        "status": span.status.status_code.name,
        "schema_url": span.instrumentation_scope.schema_url if span.instrumentation_scope else None,
        "attributes": dict(span.attributes or {}),
    }


def make_tracer(path: Path, otlp_endpoint: str | None = None) -> tuple[Tracer, TracerProvider]:
    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
    provider.add_span_processor(SimpleSpanProcessor(JsonlSpanExporter(path)))
    if otlp_endpoint:
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint, timeout=OTLP_TIMEOUT_S))
        )
    return provider.get_tracer("grudgekeep", schema_url=SCHEMA_URL), provider


def read_spans(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def traced_check(
    tracer: Tracer,
    client: Client,
    request: CheckRequest,
    load_receipt: Callable[[str], Receipt],
    key: bytes | None = None,
) -> tuple[CheckResult, Receipt]:
    url = urlparse(client.base_url)
    with tracer.start_as_current_span(
        SPAN_NAME, kind=trace.SpanKind.CLIENT, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            return _traced(span, url, client, request, load_receipt, key)
        except Exception as err:
            span.set_status(Status(StatusCode.ERROR, type(err).__name__))
            raise


def _claim_attributes(request: CheckRequest, key: bytes | None) -> dict[str, str]:
    if key is None:
        return {}
    try:
        claims = request.claims()
    except (KeyError, TypeError, ValueError):
        return {}
    raw = rfc8785.dumps([c.to_dict() for c in minimize_claims(key, claims)])
    return {CLAIMS_ATTR: raw.decode(), CLAIMS_SHA_ATTR: hashlib.sha256(raw).hexdigest()}


def _traced(
    span: Span,
    url: ParseResult,
    client: Client,
    request: CheckRequest,
    load_receipt: Callable[[str], Receipt],
    key: bytes | None,
) -> tuple[CheckResult, Receipt]:
    span.set_attributes(
        {
            server_attributes.SERVER_ADDRESS: url.hostname or "",
            server_attributes.SERVER_PORT: url.port or 0,
            "medverify.run": request.run,
            "medverify.attempt": request.attempt,
            "medverify.checks": list(request.checks),
        }
    )
    span.set_attributes(_claim_attributes(request, key))
    result = client.check(request)
    receipt = load_receipt(result.receipt_sha256)
    span.set_attributes(
        {
            "medverify.verdict": result.verdict,
            "medverify.finding_codes": list(result.finding_codes),
            "medverify.quarter": receipt.quarter,
            "medverify.level": result.level,
            "medverify.receipt_sha256": result.receipt_sha256,
        }
    )
    return result, receipt
