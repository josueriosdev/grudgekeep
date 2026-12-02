from __future__ import annotations

import argparse
import sys
from pathlib import Path

from grudgekeep.core.client import Client, ClientError
from grudgekeep.core.daemon import Daemon, DaemonError, MedverifyBuild, locate_medverify
from grudgekeep.core.receipts import ReceiptError, ReceiptStore, ReceiptVerifier
from grudgekeep.demo import run_demo
from grudgekeep.replay.bundle import BundleError, save
from grudgekeep.replay.importer import ImportRefused, Incident, build_bundle, load_incident
from grudgekeep.replay.runner import ReplayError
from grudgekeep.telemetry.source import JaegerSource, TraceSourceError

QUARTERS = ("2026q3", "2026q4")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="grudgekeep")
    commands = parser.add_subparsers(dest="command")
    demo = commands.add_parser("demo", help="run the whole loop against a local MedVerify daemon")
    demo.add_argument("--medverify-dir", type=Path, help="built medverify-fhir checkout")
    demo.add_argument("--work-dir", type=Path, default=Path(".grudgekeep") / "demo")
    demo.add_argument("--otlp-endpoint", help="also send spans to this OTLP/HTTP traces URL")
    imp = commands.add_parser("import", help="turn a trace in Jaeger into a saved test")
    imp.add_argument("trace_id")
    imp.add_argument(
        "--jaeger", required=True, help="Jaeger query URL, e.g. http://localhost:16686"
    )
    imp.add_argument("--label", default="imported")
    imp.add_argument("--medverify-dir", type=Path, help="built medverify-fhir checkout")
    imp.add_argument("--work-dir", type=Path, default=Path(".grudgekeep") / "import")
    return parser


def _import(build: MedverifyBuild, args: argparse.Namespace, incident: Incident) -> int:
    if incident.quarter not in QUARTERS:
        raise ImportRefused(f"no daemon for quarter {incident.quarter!r}; have {QUARTERS}")
    work_dir = args.work_dir.resolve()
    with Daemon(build, work_dir / incident.quarter, quarter=incident.quarter) as daemon:
        client = Client(daemon.base_url, daemon.token)
        store = ReceiptStore(daemon.audit_dir, ReceiptVerifier(build.cli, daemon.public_key_path))

        def check(request):
            result = client.check(request)
            return result, store.load(result.receipt_sha256)

        bundle = build_bundle(incident, check, args.label)
    print(f"saved {save(bundle, work_dir / 'bundles')} (not promoted)")
    return 0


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
        if args.command == "import":
            return _import(build, args, load_incident(JaegerSource(args.jaeger), args.trace_id))
        steps = run_demo(build, args.work_dir, otlp_endpoint=args.otlp_endpoint)
    except (
        DaemonError,
        ClientError,
        ReceiptError,
        BundleError,
        ReplayError,
        ImportRefused,
        TraceSourceError,
    ) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    return 0 if all(s.ok for s in steps) else 1
