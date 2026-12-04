from __future__ import annotations

import hashlib
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

VERSION = "2.23.0"
PINNED_SHA256 = {
    "jaeger-2.23.0-darwin-arm64": "fb661d1a680697f9d1134b221fa3b99c9e0b58fad96de5982589e0d343a5b448"
}

CONFIG = """\
service:
  extensions: [jaeger_storage, jaeger_query]
  pipelines:
    traces:
      receivers: [otlp]
      processors: [batch]
      exporters: [jaeger_storage_exporter]
  telemetry:
    metrics:
      level: none
    logs:
      level: warn
extensions:
  jaeger_query:
    storage:
      traces: store
    http:
      endpoint: 127.0.0.1:{query}
    grpc:
      endpoint: 127.0.0.1:{grpc}
  jaeger_storage:
    backends:
      store:
        memory:
          max_traces: 1000
receivers:
  otlp:
    protocols:
      http:
        endpoint: 127.0.0.1:{otlp}
processors:
  batch:
    timeout: 100ms
exporters:
  jaeger_storage_exporter:
    trace_storage: store
"""


def verified(binary: Path) -> bool:
    expected = PINNED_SHA256.get(binary.parent.name)
    return expected is not None and hashlib.sha256(binary.read_bytes()).hexdigest() == expected


def find_binary(root: Path) -> Path | None:
    override = os.environ.get("GRUDGEKEEP_JAEGER_DIR")
    path = Path(override) if override else root / ".grudgekeep" / "tools" / "jaeger"
    candidates = [path, path / "jaeger", *sorted(path.glob("jaeger-*/jaeger"))]
    return next((c for c in candidates if c.is_file()), None)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def run_jaeger(binary: Path, work_dir: Path) -> Iterator[tuple[str, str]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    ports = {"query": free_port(), "grpc": free_port(), "otlp": free_port()}
    config = work_dir / "jaeger.yaml"
    config.write_text(CONFIG.format(**ports))
    log = (work_dir / "jaeger.log").open("w")
    proc = subprocess.Popen(
        [str(binary), "--config", f"file:{config}"], stdout=log, stderr=subprocess.STDOUT
    )
    base = f"http://127.0.0.1:{ports['query']}"
    try:
        deadline = time.monotonic() + 30
        while True:
            if proc.poll() is not None:
                raise RuntimeError(f"jaeger exited early; see {work_dir / 'jaeger.log'}")
            try:
                urllib.request.urlopen(base + "/", timeout=1).close()
                break
            except (urllib.error.URLError, OSError):
                if time.monotonic() > deadline:
                    raise RuntimeError("jaeger did not start in 30 s") from None
                time.sleep(0.2)
        yield base, f"http://127.0.0.1:{ports['otlp']}/v1/traces"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
