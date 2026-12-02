from __future__ import annotations

import copy
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any, Literal

import rfc8785

API = "medverify.check/v1"
NCCI_LINE_DOMAIN = b"MedVerify NCCI line v1\x00"

Verdict = Literal["pass", "fail"]


def line_digest(line: Mapping[str, Any]) -> str:
    return hashlib.sha256(NCCI_LINE_DOMAIN + rfc8785.dumps(dict(line))).hexdigest()


@dataclass(frozen=True)
class Diagnostic:
    code: str
    locator: str


@dataclass(frozen=True)
class CheckResult:
    verdict: Verdict
    diagnostics: tuple[Diagnostic, ...]
    receipt_sha256: str
    api: str
    level: str

    @classmethod
    def from_response(cls, body: Mapping[str, Any]) -> CheckResult:
        view = body["agent_view"]
        return cls(
            verdict=view["verdict"],
            diagnostics=tuple(
                Diagnostic(code=d["code"], locator=d["locator"])
                for d in view.get("diagnostics", ())
            ),
            receipt_sha256=body["receipt_sha256"],
            api=body["api"],
            level=body["level"],
        )

    @property
    def finding_codes(self) -> tuple[str, ...]:
        return tuple(sorted({d.code for d in self.diagnostics}))


@dataclass(frozen=True)
class NcciLine:
    code: str
    date: str
    setting: str = "practitioner"
    beneficiary: str = "synthetic-beneficiary"
    billing_provider: str = "synthetic-provider"
    units: int = 1
    modifiers: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "beneficiary": self.beneficiary,
            "billing_provider": self.billing_provider,
            "date": self.date,
            "setting": self.setting,
            "code": self.code,
            "units": self.units,
            "modifiers": list(self.modifiers),
        }

    def digest(self) -> str:
        return line_digest(self.to_dict())


@dataclass(frozen=True)
class Claim:
    name: str
    lines: tuple[NcciLine, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "lines": [line.to_dict() for line in self.lines]}


def has_lines(claims: tuple[Claim, ...]) -> bool:
    return bool(claims) and all(c.lines for c in claims)


@dataclass(frozen=True)
class CheckRequest:
    run: str
    attempt: str
    checks: tuple[str, ...]
    candidate: Mapping[str, Any]
    bindings: Mapping[str, Any]
    diagnostic_level: str = "L2"

    def __post_init__(self) -> None:
        missing = set(self.candidate) - set(self.checks)
        if missing:
            raise ValueError(f"candidate domains not in checks: {sorted(missing)}")
        empty = set(self.checks) - set(self.candidate)
        if empty:
            raise ValueError(f"checks without a candidate: {sorted(empty)}")

    @classmethod
    def ncci(cls, run: str, attempt: str, claims: tuple[Claim, ...]) -> CheckRequest:
        return cls(
            run=run,
            attempt=attempt,
            checks=("ncci",),
            candidate={
                "ncci": {
                    "claims": [{"lines": [line.to_dict() for line in c.lines]} for c in claims]
                }
            },
            bindings={
                "ncci_claims": [
                    {"claim": c.name, "lines": [line.digest() for line in c.lines]} for c in claims
                ]
            },
        )

    def claims(self) -> tuple[Claim, ...]:
        names = [entry["claim"] for entry in self.bindings["ncci_claims"]]
        return tuple(
            Claim(
                name=name,
                lines=tuple(
                    NcciLine(**{**line, "modifiers": tuple(line["modifiers"])})
                    for line in raw["lines"]
                ),
            )
            for name, raw in zip(names, self.candidate["ncci"]["claims"], strict=True)
        )

    def to_body(self) -> dict[str, Any]:
        return copy.deepcopy(
            {
                "api": API,
                "run": self.run,
                "attempt": self.attempt,
                "checks": list(self.checks),
                "bindings": self.bindings,
                "diagnostic_level": self.diagnostic_level,
                "candidate": self.candidate,
            }
        )


@dataclass(frozen=True)
class Receipt:
    schema_version: int
    engine_version: str
    engine_build: str
    index_digest: str
    policy_digest: str
    run: str
    attempt: str
    quarter: str
    checks: tuple[str, ...]
    evaluated: Mapping[str, int]
    diagnostic_level: str
    outcome: str
    finding_codes: tuple[str, ...]
    input_commitment: str
    verdict_commitment: str
    issued_at: int
    elapsed_us: int

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> Receipt:
        values = {f.name: payload[f.name] for f in fields(cls)}
        values["checks"] = tuple(values["checks"])
        values["finding_codes"] = tuple(values["finding_codes"])
        values["evaluated"] = dict(values["evaluated"])
        return cls(**values)
