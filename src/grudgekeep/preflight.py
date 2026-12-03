from __future__ import annotations

import http.client
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from grudgekeep.core.daemon import QUARTERS, MedverifyBuild, locate_medverify

MIN_PYTHON = (3, 12)
MEDVERIFY_TESTED = "c53472c4e005"
BUILD_DOC = Path("docs") / "LAYER1.md"
FIX_CHECKOUT = (
    "pass --medverify-dir, set GRUDGEKEEP_MEDVERIFY_DIR, "
    "or clone github.com/koolestasian/medverify-fhir next to this repo"
)
FIX_PYTHON = "install Python 3.12 or newer (uv fetches it for you)"
FIX_UV = "install uv: https://docs.astral.sh/uv/"
FIX_JAEGER = "optional, for the trace view: run Jaeger v2 (https://www.jaegertracing.io/)"
FIX_VERSION = "if something fails, check out the tested commit or update Grudgekeep"


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""
    required: bool = True

    def render(self) -> str:
        if self.ok:
            return f"ok   {self.name}: {self.detail}"
        if self.required:
            return f"FAIL {self.name}: {self.detail}\n     fix: {self.fix}"
        return f"warn {self.name}: {self.detail}\n     {self.fix}"


def jaeger_reachable(url: str, timeout: float = 1.0) -> bool:
    if not url.startswith(("http://", "https://")):
        return False
    try:
        urllib.request.urlopen(url, timeout=timeout).close()
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        return False
    return True


def blockers(checks: list[Check]) -> list[Check]:
    return [c for c in checks if c.required and not c.ok]


def _piece(name: str, paths: list[Path], fix: str) -> Check:
    absent = [str(p) for p in paths if not p.exists()]
    detail = f"not built: {', '.join(absent)}" if absent else f"found {paths[0]}"
    return Check(name, not absent, detail, fix)


def _build_fix(root: Path) -> str:
    doc = root / BUILD_DOC
    return f"build it as described in {doc if doc.is_file() else 'the medverify-fhir README'}"


def _version(root: Path) -> Check:
    if not (root / ".git").exists():
        detail = f"cannot tell (not a git checkout); tested with {MEDVERIFY_TESTED}"
        return Check("medverify-fhir version", False, detail, FIX_VERSION, False)
    try:
        head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        detail = f"cannot tell (not a git checkout); tested with {MEDVERIFY_TESTED}"
        return Check("medverify-fhir version", False, detail, FIX_VERSION, False)
    if head.startswith(MEDVERIFY_TESTED):
        return Check("medverify-fhir version", True, f"at the tested commit {MEDVERIFY_TESTED}")
    detail = f"checkout at {head[:12]}, tested with {MEDVERIFY_TESTED}"
    return Check("medverify-fhir version", False, detail, FIX_VERSION, False)


def _checkout(root: Path) -> list[Check]:
    build = MedverifyBuild(root)
    fix = _build_fix(root)
    checks = [
        _version(root),
        _piece("daemon binary", [build.daemon], fix),
        _piece("receipt checker", [build.cli], fix),
        _piece("ICD-10 table", [build.icd10_set], fix),
    ]
    for quarter in QUARTERS:
        tables = build.index_dir(quarter)
        files = [tables / "ncci_ptp.bin", tables / "ncci_mue.bin"]
        checks.append(_piece(f"NCCI tables {quarter}", files, fix))
    return checks


def run_checks(
    medverify_dir: Path | None,
    jaeger_url: str | None,
    python: tuple[int, int] = (sys.version_info.major, sys.version_info.minor),
) -> list[Check]:
    version = ".".join(map(str, python))
    uv = shutil.which("uv")
    checks = [
        Check("python", python >= MIN_PYTHON, version, FIX_PYTHON),
        Check("uv", uv is not None, uv or "not found (only for `uv run`)", FIX_UV, False),
    ]
    root = medverify_dir if medverify_dir is not None else locate_medverify()
    if root is None or not root.is_dir():
        detail = "not found" if root is None else f"not found: {root}"
        checks.append(Check("medverify-fhir", False, detail, FIX_CHECKOUT))
    elif not (root / "Cargo.toml").is_file():
        detail = f"not a medverify-fhir checkout (no Cargo.toml): {root}"
        checks.append(Check("medverify-fhir", False, detail, FIX_CHECKOUT))
    else:
        checks.append(Check("medverify-fhir", True, f"found {root}"))
        checks += _checkout(root)
    if jaeger_url:
        up = jaeger_reachable(jaeger_url)
        detail = f"{'reachable' if up else 'not reachable'} at {jaeger_url}"
        checks.append(Check("jaeger", up, detail, FIX_JAEGER, False))
    return checks
