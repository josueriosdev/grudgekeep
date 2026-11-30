from __future__ import annotations

import argparse
import sys
from pathlib import Path

from grudgekeep.core.client import ClientError
from grudgekeep.core.daemon import DaemonError, MedverifyBuild, locate_medverify
from grudgekeep.core.receipts import ReceiptError
from grudgekeep.demo import run_demo
from grudgekeep.replay.bundle import BundleError
from grudgekeep.replay.runner import ReplayError

QUARTERS = ("2026q3", "2026q4")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="grudgekeep")
    commands = parser.add_subparsers(dest="command")
    demo = commands.add_parser("demo", help="run the whole loop against a local MedVerify daemon")
    demo.add_argument("--medverify-dir", type=Path, help="built medverify-fhir checkout")
    demo.add_argument("--work-dir", type=Path, default=Path(".grudgekeep") / "demo")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    root = args.medverify_dir.resolve() if args.medverify_dir else locate_medverify()
    if root is None:
        print("medverify-fhir not found; pass --medverify-dir", file=sys.stderr)
        return 2
    build = MedverifyBuild(root)
    if missing := build.missing(*QUARTERS):
        print("medverify-fhir is not built: " + ", ".join(map(str, missing)), file=sys.stderr)
        return 2
    try:
        steps = run_demo(build, args.work_dir)
    except (DaemonError, ClientError, ReceiptError, BundleError, ReplayError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    return 0 if all(s.ok for s in steps) else 1
