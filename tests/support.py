from grudgekeep.core.types import Claim, NcciLine


def real_claims() -> tuple[Claim, ...]:
    lines = tuple(
        NcciLine(
            code=code,
            date="2026-08-12",
            beneficiary="REAL-BENE-777",
            billing_provider="REAL-PROV-888",
            modifiers=("25",) if code == "Y9024" else (),
        )
        for code in ("Y9001", "Y9024")
    )
    return (Claim(name="REAL-CLAIM-999", lines=lines),)
