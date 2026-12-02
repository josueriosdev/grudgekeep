from __future__ import annotations

from grudgekeep.core.client import Client
from grudgekeep.core.daemon import Daemon, MedverifyBuild
from grudgekeep.core.receipts import ReceiptStore, ReceiptVerifier


def connect(build: MedverifyBuild, daemon: Daemon) -> tuple[Client, ReceiptStore]:
    client = Client(daemon.base_url, daemon.token)
    store = ReceiptStore(daemon.audit_dir, ReceiptVerifier(build.cli, daemon.public_key_path))
    return client, store
