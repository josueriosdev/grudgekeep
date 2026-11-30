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

## Tests

```sh
uv run pytest
```

The live tests start real daemons and are skipped without a built checkout. No test mocks the daemon.

## License

Apache 2.0. See [LICENSE](LICENSE).
