from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import rfc8785

from grudgekeep.core.types import CheckRequest, CheckResult, Claim, NcciLine, Receipt, has_lines
from grudgekeep.incidents.minimize import minimize_claims

FORMAT = "grudgekeep.bundle/v1"
BUNDLE_ID = re.compile(r"[0-9a-f]+")

Check = Callable[[CheckRequest], tuple[CheckResult, Receipt]]


class BundleError(ValueError):
    pass


@dataclass(frozen=True)
class Expectation:
    verdict: str
    finding_codes: tuple[str, ...] = ()

    @classmethod
    def of(cls, result: CheckResult) -> Expectation:
        return cls(result.verdict, result.finding_codes)

    def matches(self, result: CheckResult) -> bool:
        return (self.verdict, tuple(sorted(self.finding_codes))) == (
            result.verdict,
            result.finding_codes,
        )


@dataclass(frozen=True)
class Baseline:
    quarter: str
    index_digest: str
    policy_digest: str
    engine_build: str
    receipt_sha256: str

    @classmethod
    def of(cls, result: CheckResult, receipt: Receipt) -> Baseline:
        return cls(
            quarter=receipt.quarter,
            index_digest=receipt.index_digest,
            policy_digest=receipt.policy_digest,
            engine_build=receipt.engine_build,
            receipt_sha256=result.receipt_sha256,
        )


@dataclass(frozen=True)
class Bundle:
    id: str
    label: str
    recorded: tuple[Claim, ...]
    observed: Expectation
    expected: Expectation
    baseline: Baseline
    promoted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "id": self.id,
            "label": self.label,
            "promoted": self.promoted,
            "recorded": [c.to_dict() for c in self.recorded],
            "observed": asdict(self.observed),
            "expected": asdict(self.expected),
            "baseline": asdict(self.baseline),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Bundle:
        if data.get("format") != FORMAT:
            raise BundleError(f"unknown bundle format: {data.get('format')!r}")
        recorded = tuple(
            Claim(
                name=c["name"],
                lines=tuple(
                    NcciLine(**{**line, "modifiers": tuple(line["modifiers"])})
                    for line in c["lines"]
                ),
            )
            for c in data.get("recorded", ())
        )
        if not has_lines(recorded):
            raise BundleError("bundle has no recorded agent output")
        _check_id(data["id"])
        if not isinstance(data["promoted"], bool):
            raise BundleError(f"promoted must be true or false, got {data['promoted']!r}")
        return cls(
            id=data["id"],
            label=data["label"],
            recorded=recorded,
            observed=_expectation(data["observed"]),
            expected=_expectation(data["expected"]),
            baseline=Baseline(**data["baseline"]),
            promoted=data["promoted"],
        )


def _check_id(bundle_id: object) -> None:
    if not isinstance(bundle_id, str) or not BUNDLE_ID.fullmatch(bundle_id):
        raise BundleError(f"bundle id must be lowercase hex characters, got {bundle_id!r}")


def _expectation(data: dict[str, Any]) -> Expectation:
    return Expectation(data["verdict"], tuple(data["finding_codes"]))


def bundle_id(claims: tuple[Claim, ...]) -> str:
    return hashlib.sha256(rfc8785.dumps([c.to_dict() for c in claims])).hexdigest()[:16]


def capture(
    check: Check,
    claims: tuple[Claim, ...],
    original: CheckResult,
    key: bytes,
    label: str,
    run: str,
) -> Bundle:
    safe = minimize_claims(key, claims)
    result, receipt = check(CheckRequest.ncci(run, "capture", safe))
    if not Expectation.of(original).matches(result):
        raise BundleError("minimizing changed the verdict; refusing to save")
    return Bundle(
        id=bundle_id(safe),
        label=label,
        recorded=safe,
        observed=Expectation.of(result),
        expected=Expectation("pass"),
        baseline=Baseline.of(result, receipt),
    )


def promote(bundle: Bundle, expected: Expectation | None = None) -> Bundle:
    return replace(bundle, promoted=True, expected=expected or bundle.expected)


def save(bundle: Bundle, directory: Path) -> Path:
    _check_id(bundle.id)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{bundle.id}.json"
    path.write_text(json.dumps(bundle.to_dict(), indent=2, sort_keys=True) + "\n")
    return path


def load(path: Path) -> Bundle:
    return Bundle.from_dict(json.loads(Path(path).read_text()))
