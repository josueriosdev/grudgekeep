import socket
import threading
from contextlib import contextmanager
from http.server import HTTPServer

from grudgekeep.core.types import Claim, NcciLine
from grudgekeep.replay.bundle import Baseline, Bundle, Expectation


@contextmanager
def http_server(handler):
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def not_http_server():
    listener = socket.create_server(("127.0.0.1", 0))

    def answer():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            with conn:
                conn.recv(1024)
                conn.sendall(b"NOT HTTP\r\n\r\n")

    threading.Thread(target=answer, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        listener.close()


def real_claims() -> tuple[Claim, ...]:
    lines = tuple(
        NcciLine(
            code=code,
            date="2026-08-12",
            beneficiary="REAL-BENE-777",
            billing_provider="REAL-PROV-888",
            modifiers=("25",) if code == "Y9024" else (),
        )
        for code in ("Y9001", "Y9024")
    )
    return (Claim(name="REAL-CLAIM-999", lines=lines),)


def fake_bundle(bundle_id: str, promoted: bool = False, label: str = "ptp") -> Bundle:
    claim = Claim(
        name="claim-0123456789abcdef",
        lines=(
            NcciLine(
                code="Y9001",
                date="2026-08-12",
                beneficiary="bene-0123456789abcdef",
                billing_provider="prov-0123456789abcdef",
            ),
        ),
    )
    return Bundle(
        id=bundle_id,
        label=label,
        recorded=(claim,),
        observed=Expectation("fail", ("ptp_modifier_prohibited",)),
        expected=Expectation("pass"),
        baseline=Baseline("2026q3", "i" * 8, "p" * 8, "build", "r" * 8),
        promoted=promoted,
    )
