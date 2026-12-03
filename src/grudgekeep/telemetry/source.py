from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from typing import Any, Protocol


class TraceNotFound(LookupError):
    pass


class TraceSourceError(RuntimeError):
    pass


class TraceSource(Protocol):
    def get_trace(self, trace_id: str) -> list[dict[str, Any]]: ...


def _value(raw: dict[str, Any]) -> Any:
    if "stringValue" in raw:
        return raw["stringValue"]
    if "intValue" in raw:
        return int(raw["intValue"])
    if "doubleValue" in raw:
        return raw["doubleValue"]
    if "boolValue" in raw:
        return raw["boolValue"]
    if "arrayValue" in raw:
        return [_value(v) for v in raw["arrayValue"].get("values", ())]
    raise TraceSourceError(f"unsupported attribute value: {sorted(raw)}")


def flatten(payload: dict[str, Any]) -> list[dict[str, Any]]:
    spans = []
    for resource in payload["result"]["resourceSpans"]:
        for scope in resource.get("scopeSpans", ()):
            for span in scope.get("spans", ()):
                spans.append(
                    {
                        "name": span["name"],
                        "trace_id": span["traceId"],
                        "span_id": span["spanId"],
                        "schema_url": scope.get("schemaUrl"),
                        "attributes": {
                            a["key"]: _value(a["value"]) for a in span.get("attributes", ())
                        },
                    }
                )
    return spans


class JaegerSource:
    def __init__(self, base_url: str, timeout: float = 10) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def get_trace(self, trace_id: str) -> list[dict[str, Any]]:
        url = f"{self.base_url}/api/v3/traces/{trace_id}"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as response:
                payload = json.load(response)
        except urllib.error.HTTPError as err:
            if err.code == 404:
                raise TraceNotFound(trace_id) from None
            raise TraceSourceError(f"jaeger answered {err.code} for {url}") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise TraceSourceError(
                f"jaeger answered with something that is not JSON for {url}"
            ) from None
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as err:
            raise TraceSourceError(f"cannot reach jaeger at {self.base_url}: {err}") from None
        try:
            return flatten(payload)
        except (KeyError, TypeError) as err:
            raise TraceSourceError(f"unexpected jaeger response shape: {err!r}") from None


def wait_for_trace(
    source: TraceSource, trace_id: str, seconds: float = 10.0
) -> list[dict[str, Any]]:
    deadline = time.monotonic() + seconds
    while True:
        try:
            return source.get_trace(trace_id)
        except TraceNotFound:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)
