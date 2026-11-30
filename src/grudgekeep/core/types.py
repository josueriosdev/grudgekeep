from dataclasses import dataclass
from typing import Literal

Verdict = Literal["pass", "fail"]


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
