# Grudgekeep

Saves an AI agent's failures as safe, replayable tests. Flags a test when the rules it was made under have changed.

## How it works

1. The agent's output goes to a local [MedVerify](https://github.com/koolestasian/medverify-fhir) daemon, which checks it and signs a receipt.
2. Grudgekeep verifies the receipt.
3. A failure is saved as a test. Patient, provider and claim ids are swapped for fake ones, and the verdict stays the same.
4. Later you replay the test against a live daemon.

A replay ends in one of four outcomes:

| Outcome | Meaning |
|---|---|
| pass | The agent now gets the expected verdict. |
| agent regression | The agent still fails the test. |
| stale fixture | The rules changed (for example a new quarter), so the test is out of date. |
| verifier changed | The daemon build changed, so the verdict can't be compared. |

## Setup

You need [uv](https://docs.astral.sh/uv/) and a built `medverify-fhir` checkout. Build it by following its `docs/LAYER1.md`. It must include the daemon, the `medverify verify-receipt` command, and the 2026 Q3 and Q4 tables.

Grudgekeep finds the checkout in a parent folder named `medverify-fhir`. Otherwise set `GRUDGEKEEP_MEDVERIFY_DIR` to its path.

## Demo

```sh
uv run grudgekeep demo
```

What it shows:

- A buggy agent is blocked and a fixed one passes.
- Both receipts verify, and a tampered one is rejected.
- The failure is saved as a safe test.
- On Q3 rules the buggy agent is flagged as a regression and the fixed one passes.
- On Q4 rules the same test is flagged stale.

## Import from a trace

Spans can go to [Jaeger](https://www.jaegertracing.io/) v2, and a trace there can become a saved test.

```sh
uv run grudgekeep demo --otlp-endpoint http://localhost:4318/v1/traces
uv run grudgekeep import <trace-id> --jaeger http://localhost:16686
```

The first command prints the trace id of the buggy check. The saved test is not promoted until a person approves it.

How it stays safe:

- Each span carries the claim with fake ids, plus a hash of it.
- Import refuses a cut claim, real (non-fake) ids, a changed quarter or verdict, and a bad trace id.
- The hash catches cutting and corruption. It does not stop a forged span.

## Tests

```sh
uv run pytest
```

- Tests that need the daemon are skipped without a built checkout.
- Jaeger tests need the v2.23.0 binary in `.grudgekeep/tools/jaeger/` or at `GRUDGEKEEP_JAEGER_DIR`. They are skipped without it.
- No test mocks the daemon.

## License

Apache 2.0. See [LICENSE](LICENSE).
