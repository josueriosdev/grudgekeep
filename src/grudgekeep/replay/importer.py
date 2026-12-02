from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from grudgekeep.core.types import CheckRequest, Claim, NcciLine, has_lines
from grudgekeep.replay.bundle import Baseline, Bundle, Check, Expectation, bundle_id
from grudgekeep.telemetry.exporter import CLAIMS_ATTR, CLAIMS_SHA_ATTR, SCHEMA_URL, SPAN_NAME
from grudgekeep.telemetry.source import TraceNotFound, TraceSource

REQUIRED = (
    CLAIMS_ATTR,
    CLAIMS_SHA_ATTR,
    "medverify.verdict",
    "medverify.finding_codes",
    "medverify.quarter",
)


TRACE_ID = re.compile(r"[0-9a-f]{32}")
FAKE_ID = {
    "claim": re.compile(r"claim-[0-9a-f]{16}"),
    "beneficiary": re.compile(r"bene-[0-9a-f]{16}"),
    "billing_provider": re.compile(r"prov-[0-9a-f]{16}"),
}
TYPES = {
    CLAIMS_ATTR: str,
    CLAIMS_SHA_ATTR: str,
    "medverify.verdict": str,
    "medverify.finding_codes": list,
    "medverify.quarter": str,
}


class ImportRefused(ValueError):
    pass


@dataclass(frozen=True)
class Incident:
    trace_id: str
    claims: tuple[Claim, ...]
    observed: Expectation
    quarter: str


def _parse_claims(raw: str) -> tuple[Claim, ...]:
    try:
        claims = tuple(
            Claim(
                name=c["name"],
                lines=tuple(
                    NcciLine(**{**line, "modifiers": tuple(line["modifiers"])})
                    for line in c["lines"]
                ),
            )
            for c in json.loads(raw)
        )
    except (ValueError, KeyError, TypeError) as err:
        raise ImportRefused(f"claim in the span cannot be read: {err!r}") from None
    if not has_lines(claims):
        raise ImportRefused("claim in the span has no lines")
    for claim in claims:
        ids = [("claim", claim.name)]
        ids += [("beneficiary", line.beneficiary) for line in claim.lines]
        ids += [("billing_provider", line.billing_provider) for line in claim.lines]
        if any(not (isinstance(v, str) and FAKE_ID[k].fullmatch(v)) for k, v in ids):
            raise ImportRefused("claim in the span is not minimized (ids are not fake ids)")
    return claims


def load_incident(source: TraceSource, trace_id: str) -> Incident:
    if not TRACE_ID.fullmatch(trace_id):
        raise ImportRefused("trace id must be 32 lowercase hex characters")
    try:
        spans = source.get_trace(trace_id)
    except TraceNotFound:
        raise ImportRefused(f"trace {trace_id} not found") from None
    ours = [s for s in spans if s["name"] == SPAN_NAME and s["schema_url"] == SCHEMA_URL]
    if not ours:
        raise ImportRefused(f"trace {trace_id} has no {SPAN_NAME} span with schema {SCHEMA_URL}")
    if len(ours) > 1:
        raise ImportRefused(f"trace {trace_id} has more than one {SPAN_NAME} span")
    attrs = ours[0]["attributes"]
    if missing := [name for name in REQUIRED if name not in attrs]:
        raise ImportRefused(f"span is missing {', '.join(missing)}")
    if wrong := [n for n, t in TYPES.items() if not isinstance(attrs[n], t)]:
        raise ImportRefused(f"span has attributes of the wrong type: {', '.join(wrong)}")
    if not all(isinstance(code, str) for code in attrs["medverify.finding_codes"]):
        raise ImportRefused("span has attributes of the wrong type: medverify.finding_codes")
    raw = attrs[CLAIMS_ATTR]
    if hashlib.sha256(raw.encode()).hexdigest() != attrs[CLAIMS_SHA_ATTR]:
        raise ImportRefused("claim in the span does not match its hash (cut or edited)")
    return Incident(
        trace_id=trace_id,
        claims=_parse_claims(raw),
        observed=Expectation(attrs["medverify.verdict"], tuple(attrs["medverify.finding_codes"])),
        quarter=attrs["medverify.quarter"],
    )


def build_bundle(incident: Incident, check: Check, label: str) -> Bundle:
    result, receipt = check(
        CheckRequest.ncci("import", f"import-{incident.trace_id[:8]}", incident.claims)
    )
    if receipt.quarter != incident.quarter:
        raise ImportRefused(
            f"span was checked on {incident.quarter}, the daemon is on {receipt.quarter}"
        )
    if not incident.observed.matches(result):
        raise ImportRefused(
            f"verdict changed: span said {incident.observed.verdict} "
            f"{list(incident.observed.finding_codes)}, daemon says {result.verdict} "
            f"{list(result.finding_codes)}"
        )
    return Bundle(
        id=bundle_id(incident.claims),
        label=label,
        recorded=incident.claims,
        observed=Expectation.of(result),
        expected=Expectation("pass"),
        baseline=Baseline.of(result, receipt),
    )
