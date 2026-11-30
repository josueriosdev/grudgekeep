from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import replace
from pathlib import Path

from grudgekeep.core.types import Claim, NcciLine

KEY_BYTES = 32
ID_HEX = 16


def load_or_create_key(path: Path) -> bytes:
    path = Path(path)
    if path.exists():
        key = bytes.fromhex(path.read_text().strip())
        if len(key) != KEY_BYTES:
            raise ValueError(f"minimizer key must be {KEY_BYTES} bytes")
        return key
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(KEY_BYTES)
    path.write_text(key.hex() + "\n")
    path.chmod(0o600)
    return key


def fake_id(key: bytes, kind: str, value: str) -> str:
    mac = hmac.new(key, f"{kind}\x00{value}".encode(), hashlib.sha256).hexdigest()
    return f"{kind}-{mac[:ID_HEX]}"


def minimize_line(key: bytes, line: NcciLine) -> NcciLine:
    return replace(
        line,
        beneficiary=fake_id(key, "bene", line.beneficiary),
        billing_provider=fake_id(key, "prov", line.billing_provider),
    )


def minimize_claims(key: bytes, claims: tuple[Claim, ...]) -> tuple[Claim, ...]:
    return tuple(
        Claim(
            name=fake_id(key, "claim", claim.name),
            lines=tuple(minimize_line(key, line) for line in claim.lines),
        )
        for claim in claims
    )
