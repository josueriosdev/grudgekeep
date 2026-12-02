from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from grudgekeep.core.client import ClientError
from grudgekeep.core.daemon import Daemon, DaemonError, MedverifyBuild, locate_medverify
from grudgekeep.core.receipts import ReceiptError
from grudgekeep.core.session import connect
from grudgekeep.core.types import CheckRequest, CheckResult, Receipt
from grudgekeep.demo import run_demo
from grudgekeep.freshness.outcomes import Outcome, assess
from grudgekeep.replay.bundle import Bundle, BundleError, Check, save
from grudgekeep.replay.importer import ImportRefused, Incident, build_bundle, load_incident
from grudgekeep.replay.library import find, load_all
from grudgekeep.replay.runner import ReplayError, reproduce
from grudgekeep.telemetry.source import JaegerSource, TraceSourceError

QUARTERS = ("2026q3", "2026q4")
DEFAULT_BUNDLES = Path(".grudgekeep") / "bundles"


class SetupError(RuntimeError):
    pass


class Selection(NamedTuple):
    bundles: list[Bundle]
    skipped: int


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="grudgekeep")
    commands = parser.add_subparsers(dest="command")

    def add(name: str, help_text: str, *, daemon: bool, bundles: bool = True):
        sub = commands.add_parser(name, help=help_text)
        if bundles:
            sub.add_argument("--bundles-dir", type=Path, default=DEFAULT_BUNDLES)
        if daemon:
            sub.add_argument("--medverify-dir", type=Path, help="built medverify-fhir checkout")
        return sub

    demo = add(
        "demo", "run the whole loop against a local MedVerify daemon", daemon=True, bundles=False
    )
    demo.add_argument("--work-dir", type=Path, default=Path(".grudgekeep") / "demo")
    demo.add_argument("--otlp-endpoint", help="also send spans to this OTLP/HTTP traces URL")

    imp = add("import", "turn a trace in Jaeger into a saved test", daemon=True)
    imp.add_argument("trace_id")
    imp.add_argument(
        "--jaeger", required=True, help="Jaeger query URL, e.g. http://localhost:16686"
    )
    imp.add_argument("--label", default="imported")
    imp.add_argument("--work-dir", type=Path, default=Path(".grudgekeep") / "import")

    add("list", "show the saved tests", daemon=False)

    promote = add("promote", "approve a saved test so it can be replayed", daemon=False)
    promote.add_argument("test_id", help="a test id, or the start of one")

    replay = add("replay", "check that saved tests still hold on a live daemon", daemon=True)
    replay.add_argument("test_id", nargs="?", help="one test id; default is every promoted test")
    replay.add_argument("--quarter", help=f"rules to replay on, one of {', '.join(QUARTERS)}")
    replay.add_argument("--work-dir", type=Path, default=Path(".grudgekeep") / "replay")
    return parser


def _checker(build: MedverifyBuild, daemon: Daemon) -> Check:
    client, store = connect(build, daemon)

    def check(request: CheckRequest) -> tuple[CheckResult, Receipt]:
        result = client.check(request)
        return result, store.load(result.receipt_sha256)

    return check


def _require_quarter(quarter: str) -> str:
    if quarter not in QUARTERS:
        raise DaemonError(f"no daemon for quarter {quarter!r}; have {', '.join(QUARTERS)}")
    return quarter


def _locate(args: argparse.Namespace) -> MedverifyBuild:
    root = args.medverify_dir.resolve() if args.medverify_dir else locate_medverify()
    if root is None:
        raise SetupError("medverify-fhir not found; pass --medverify-dir")
    build = MedverifyBuild(root)
    if missing := build.missing(*QUARTERS):
        raise SetupError("medverify-fhir is not built: " + ", ".join(map(str, missing)))
    return build


def _demo(build: MedverifyBuild, args: argparse.Namespace) -> int:
    steps = run_demo(build, args.work_dir, otlp_endpoint=args.otlp_endpoint)
    return 0 if all(s.ok for s in steps) else 1


def _save_import(build: MedverifyBuild, args: argparse.Namespace, incident: Incident) -> int:
    quarter = _require_quarter(incident.quarter)
    with Daemon(build, args.work_dir.resolve() / quarter, quarter=quarter) as daemon:
        bundle = build_bundle(incident, _checker(build, daemon), args.label)
    print(f"saved {save(bundle, args.bundles_dir)} (not promoted)")
    return 0


def _import(build: MedverifyBuild, args: argparse.Namespace) -> int:
    return _save_import(build, args, load_incident(JaegerSource(args.jaeger), args.trace_id))


def _list(args: argparse.Namespace) -> int:
    bundles = load_all(args.bundles_dir)
    if not bundles:
        print(f"no saved tests in {args.bundles_dir}")
    for b in bundles:
        state = "promoted" if b.promoted else "not promoted"
        seen = " ".join([b.observed.verdict, *b.observed.finding_codes])
        print(f"{b.id}  {state:<12}  {b.baseline.quarter}  {seen}  {b.label}")
    return 0


def _promote(args: argparse.Namespace) -> int:
    bundle = find(args.bundles_dir, args.test_id)
    if bundle.promoted:
        print(f"{bundle.id} is already promoted")
    else:
        save(replace(bundle, promoted=True), args.bundles_dir)
        print(f"promoted {bundle.id}")
    return 0


def _select(args: argparse.Namespace) -> Selection:
    if args.test_id:
        bundle = find(args.bundles_dir, args.test_id)
        if not bundle.promoted:
            raise ReplayError(f"{bundle.id} is not promoted; run `grudgekeep promote {bundle.id}`")
        return Selection([bundle], 0)
    every = load_all(args.bundles_dir)
    promoted = [b for b in every if b.promoted]
    if not promoted:
        raise ReplayError(f"no promoted tests in {args.bundles_dir}")
    return Selection(promoted, len(every) - len(promoted))


def _replay(build: MedverifyBuild, args: argparse.Namespace) -> int:
    selection = _select(args)
    by_quarter: dict[str, list[Bundle]] = {}
    for bundle in selection.bundles:
        quarter = _require_quarter(args.quarter or bundle.baseline.quarter)
        by_quarter.setdefault(quarter, []).append(bundle)
    run = time.strftime("replay-%Y%m%d-%H%M%S")
    passed: list[bool] = []
    for quarter, group in by_quarter.items():
        with Daemon(build, args.work_dir.resolve() / quarter, quarter=quarter) as daemon:
            check = _checker(build, daemon)
            for bundle in group:
                head = f"{bundle.id}  {bundle.label}  on {quarter}:"
                try:
                    outcome = assess(reproduce(check, bundle, run))
                except ReplayError as err:
                    print(f"{head} error: {err}")
                    passed.append(False)
                else:
                    print(f"{head} {outcome.value}")
                    passed.append(outcome is Outcome.PASS)
    if selection.skipped:
        print(f"skipped {selection.skipped} not promoted")
    print(f"{sum(passed)}/{len(passed)} passed")
    return 0 if all(passed) else 1


OFFLINE = {"list": _list, "promote": _promote}
NEEDS_DAEMON = {"demo": _demo, "import": _import, "replay": _replay}


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    try:
        if args.command in OFFLINE:
            return OFFLINE[args.command](args)
        return NEEDS_DAEMON[args.command](_locate(args), args)
    except SetupError as err:
        print(err, file=sys.stderr)
        return 2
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
