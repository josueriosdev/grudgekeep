# Grudgekeep

Saves an agent's failures as safe, replayable tests and flags them when the rules change.

Every verdict comes from a local [MedVerify](https://github.com/koolestasian/medverify-fhir) daemon. Grudgekeep sends the agent's output, verifies the signed receipt, saves the failure with fake ids, and replays it later. A replay ends in one of four outcomes: pass, stale fixture, verifier changed, or agent regression.

## Setup

Build `medverify-fhir` next to this repo, following its `docs/LAYER1.md` (the daemon, `medverify verify-receipt`, and the 2026 Q3 and Q4 tables). Or point `GRUDGEKEEP_MEDVERIFY_DIR` at a built checkout.

## Demo

```sh
uv run grudgekeep demo
```

A buggy agent is blocked, a fixed one passes, both receipts verify and a tampered one is rejected. The failure is saved as a safe test. On Q3 rules the buggy agent is flagged as a regression and the fixed one passes. On Q4 rules the same test is flagged stale.

## Import from a trace

Run [Jaeger](https://www.jaegertracing.io/) v2, send the demo's spans to it, then turn the buggy check's trace into a saved test:

```sh
uv run grudgekeep demo --otlp-endpoint http://localhost:4318/v1/traces
uv run grudgekeep import <trace-id> --jaeger http://localhost:16686
```

Spans carry the claim with fake ids and a hash of it. Import refuses a claim that was cut, a claim whose ids are not fake ids, a quarter or verdict that changed, and a trace id that is not 32 hex characters. It saves the test unpromoted. The hash catches cutting and corruption, not a forged span.

## Tests

```sh
uv run pytest
```

The live tests start real daemons and are skipped without a built checkout. The Jaeger tests need the v2.23.0 binary in `.grudgekeep/tools/jaeger/` or `GRUDGEKEEP_JAEGER_DIR`, and skip without it. No test mocks the daemon.

## License

Apache 2.0. See [LICENSE](LICENSE).
