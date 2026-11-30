import cbor2
import pytest

from grudgekeep.agents import buggy_agent
from grudgekeep.core.receipts import ReceiptError, parse_receipt
from grudgekeep.core.types import CheckRequest


def test_parse_refuses_untagged_cbor():
    with pytest.raises(ReceiptError, match="COSE_Sign1"):
        parse_receipt(cbor2.dumps([b"", {}, b"{}", b""]))


def test_parse_refuses_a_detached_payload():
    with pytest.raises(ReceiptError, match="payload"):
        parse_receipt(cbor2.dumps(cbor2.CBORTag(18, [b"", {}, None, b""])))


def test_parse_refuses_a_non_canonical_payload():
    with pytest.raises(ReceiptError, match="canonical"):
        parse_receipt(cbor2.dumps(cbor2.CBORTag(18, [b"", {}, b'{"b": 1, "a": 2}', b""])))


def test_store_loads_a_verified_receipt(client_q3, store_q3):
    result = client_q3.check(CheckRequest.ncci("store", "load", buggy_agent()))
    assert store_q3.load(result.receipt_sha256).outcome == "fail"


def test_store_refuses_a_tampered_receipt(client_q3, store_q3):
    result = client_q3.check(CheckRequest.ncci("store", "tamper", buggy_agent()))
    path = store_q3.path(result.receipt_sha256)
    data = bytearray(path.read_bytes())
    data[-1] ^= 0x01
    path.write_bytes(bytes(data))
    with pytest.raises(ReceiptError, match="failed verification"):
        store_q3.load(result.receipt_sha256)
