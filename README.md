# Grudgekeep

Saves an AI agent's failures as safe, replayable tests. Flags a test when the rules it was made under have changed.

## How it works

1. The agent's output goes to a local [MedVerify](https://github.com/koolestasian/medverify-fhir) daemon, which checks it and signs a receipt.
2. Grudgekeep verifies the receipt.
3. A failure is saved as a test. Patient, provider and claim ids are swapped for fake ones, and the verdict stays the same.
4. Later you replay the test against a live daemon.

A replay ends in one of four outcomes (below). `grudgekeep replay` can report the first three. Agent regression needs an agent to run, so it comes from the `retest` function in code.

| Outcome | Meaning |
|---|---|
| pass | The test still holds: same input, same rules, same verdict. For a retest, the agent now gets the expected verdict. |
| stale fixture | The rules changed (for example a new quarter), so the test is out of date. |
| verifier changed | The daemon build changed, so the verdict can't be compared. |
| agent regression | A retest of an agent still fails the test. |

## Setup

You need [uv](https://docs.astral.sh/uv/) and a built `medverify-fhir` checkout. Build it by following its `docs/LAYER1.md`. It must include the daemon, the `medverify verify-receipt` command, and the 2026 Q3 and Q4 tables.

Grudgekeep finds the checkout in a parent folder named `medverify-fhir`. Otherwise set `GRUDGEKEEP_MEDVERIFY_DIR` to its path.

Check that everything is in place:

```sh
uv run grudgekeep doctor
```

Each missing piece is listed with what to do. Jaeger is optional.

### Depends on a MedVerify checkout

Grudgekeep is tested with `medverify-fhir` commit `c53472c4e005`. It relies on where that checkout puts its build: the daemon binary, the `medverify` command and the rule tables. If MedVerify moves or changes those, Grudgekeep can break.

- `doctor` warns when the checkout is on a different commit.
- Its fix lines point to the checkout's own build guide, so they do not go out of date.
- When moving to a newer MedVerify, run the full tests with it, then update `MEDVERIFY_TESTED` in `src/grudgekeep/preflight.py`.

## Demo

```sh
uv run grudgekeep demo
```

It tells the loop in 7 short scenes and checks each one:

1. A buggy agent bills two codes that are not allowed together and is blocked. A fixed agent passes.
2. Both receipts verify, and a tampered one is rejected.
3. The failure is saved as a safe test.
4. A person approves it with `list` and `promote`. Before that, `replay` refuses it.
5. `replay` on Q3 rules passes.
6. `replay` on Q4 rules flags the test stale.
7. In code (`retest`), the buggy agent is a regression and the fixed one passes.

It exits 0 only if every scene behaves as expected. Add `--pause 5` to wait between scenes, for example when recording.

If [Jaeger](https://www.jaegertracing.io/) v2 is running on its default ports, the demo sends its spans there and builds the test from the trace. Otherwise it builds the test directly and says so. Use `--no-jaeger` to skip the check, or `--jaeger` and `--otlp-endpoint` for other addresses.

## Import from a trace

A trace in Jaeger can become a saved test:

```sh
uv run grudgekeep import <trace-id> --jaeger http://localhost:16686
```

The demo prints the trace id of the buggy check when Jaeger is running. The saved test is not promoted until a person approves it (see below).

How it stays safe:

- Each span carries the claim with fake ids, plus a hash of it.
- Import refuses a cut claim, real (non-fake) ids, a changed quarter or verdict, and a bad trace id.
- The hash catches cutting and corruption. It does not stop a forged span.

## Saved tests

Tests live in `.grudgekeep/bundles` by default. Every command takes `--bundles-dir` to use another folder.

```sh
uv run grudgekeep list
uv run grudgekeep promote <id>
uv run grudgekeep replay
```

- `list` shows each test, whether it is promoted, its quarter and what it saw.
- `promote` approves a test. The id can be the first few characters. Only a person should run it.
- `replay` re-sends each promoted test to a live daemon and prints one outcome per test. Add an id to replay one test, or `--quarter 2026q4` to try other rules.
- `replay` exits 0 only if every test passes, so it works in scripts. It fails if no test is promoted.
- Tests that are not promoted are never replayed.

## Tests

```sh
uv run pytest
```

- Tests that need the daemon are skipped without a built checkout.
- Jaeger tests need the v2.23.0 binary in `.grudgekeep/tools/jaeger/`, or in the folder named by `GRUDGEKEEP_JAEGER_DIR`. They are skipped without it.
- No test mocks the daemon.

## License

Apache 2.0. See [LICENSE](LICENSE).
