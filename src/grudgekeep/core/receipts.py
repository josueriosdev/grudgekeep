from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import cbor2
import rfc8785

from grudgekeep.core.types import Receipt

COSE_SIGN1_TAG = 18


class ReceiptError(ValueError):
    pass


def parse_receipt(data: bytes) -> Receipt:
    decoded = cbor2.loads(data)
    if not isinstance(decoded, cbor2.CBORTag) or decoded.tag != COSE_SIGN1_TAG:
        raise ReceiptError("not a tagged COSE_Sign1 receipt")
    parts = decoded.value
    if not isinstance(parts, (list, tuple)) or len(parts) != 4 or not isinstance(parts[2], bytes):
        raise ReceiptError("COSE_Sign1 has no attached payload")
    payload = parts[2]
    fields = json.loads(payload)
    if rfc8785.dumps(fields) != payload:
        raise ReceiptError("payload is not canonical JSON")
    return Receipt.from_payload(fields)


class ReceiptVerifier:
    def __init__(self, cli: Path, public_key: Path) -> None:
        self.cli = Path(cli)
        self.public_key = Path(public_key)

    def verify(self, receipt: Path) -> bool:
        done = subprocess.run(
            [str(self.cli), "verify-receipt", str(receipt), "--public-key", str(self.public_key)],
            capture_output=True,
            timeout=60,
        )
        return done.returncode == 0


class ReceiptStore:
    def __init__(self, audit_dir: Path, verifier: ReceiptVerifier) -> None:
        self.audit_dir = Path(audit_dir)
        self.verifier = verifier

    def path(self, sha256: str) -> Path:
        return self.audit_dir / sha256 / "receipt.cose"

    def load(self, sha256: str) -> Receipt:
        path = self.path(sha256)
        if not self.verifier.verify(path):
            raise ReceiptError(f"receipt {sha256} failed verification")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise ReceiptError(f"receipt file does not match {sha256}")
        return parse_receipt(data)
