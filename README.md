# Grudgekeep

Turns an AI agent's failures into safe, replayable tests, and flags a test when the rules it was made under change.

## How it works

1. A local [MedVerify](https://github.com/koolestasian/medverify-fhir) daemon checks the agent's output and signs a receipt.
2. Grudgekeep verifies the receipt.
3. A failure is saved as a test, with fake patient, provider and claim ids and the same verdict.
4. Later, the test is replayed against a live daemon.

Each replay ends in one of four outcomes:

| Outcome | Meaning |
|---|---|
| pass | Same input, same rules, same verdict. For a retest, the agent now gets the expected verdict. |
| stale fixture | The rules changed (for example a new quarter), so the test is out of date. |
| verifier changed | The daemon build changed, so the verdicts can't be compared. |
| agent regression | A retest of an agent still fails the test. |

`grudgekeep replay` reports the first three. Agent regression needs an agent to run, so it comes from `retest` in code.

## Setup

You need [uv](https://docs.astral.sh/uv/) and a `medverify-fhir` checkout built by its `docs/LAYER1.md`, with the daemon, the `medverify verify-receipt` command and the 2026 Q3 and Q4 tables.

Clone it next to this repo, or point to it with `--medverify-dir` or `GRUDGEKEEP_MEDVERIFY_DIR`. Then check the setup:

```sh
uv run grudgekeep doctor
```

It lists each missing piece and how to fix it. Jaeger is optional.

### Depends on a MedVerify checkout

Grudgekeep is tested with `medverify-fhir` commit `c53472c4e005`. It relies on where that checkout puts the daemon, the `medverify` command and the rule tables, so it can break if MedVerify moves them.

- `doctor` warns when the checkout is on another commit. Its fix lines point to the checkout's own build guide.
- To move to a newer MedVerify, run the full tests against it, then update `MEDVERIFY_TESTED` in `src/grudgekeep/preflight.py`.

## Demo

```sh
uv run grudgekeep demo
```

It runs the loop in 7 scenes and checks each one:

1. A buggy agent bills two codes that are not allowed together and is blocked. A fixed agent passes.
2. Both receipts verify. A tampered one is rejected.
3. The failure is saved as a safe test.
4. A person approves it with `list` and `promote`. Until then, `replay` refuses it.
5. `replay` passes on Q3 rules.
6. `replay` flags the test stale on Q4 rules.
7. In code (`retest`), the buggy agent is a regression and the fixed one passes.

It exits 0 only if every scene behaves as expected. `--pause 5` waits 5 seconds between scenes, for recording. `--full` also shows each scene's details: the exact commands and their output, ports and files.

If [Jaeger](https://www.jaegertracing.io/) v2 is running on its default ports, the demo sends its spans there and builds the test from the trace. Otherwise it builds the test directly and says so. `--no-jaeger` skips the check. `--jaeger` and `--otlp-endpoint` set other addresses.

## Import from a trace

```sh
uv run grudgekeep import <trace-id> --jaeger http://localhost:16686
```

Turns a trace in Jaeger into a saved test, not yet promoted. The demo prints the buggy check's trace id when Jaeger is running.

- Each span carries the claim with fake ids, plus a hash of it.
- Import refuses a cut claim, non-fake ids, a changed quarter or verdict, and a bad trace id.
- The hash catches cutting and corruption, not a forged span.

## Saved tests

```sh
uv run grudgekeep list
uv run grudgekeep promote <id>
uv run grudgekeep replay
```

- `list` shows each test: promoted or not, its quarter, and what it saw.
- `promote` approves a test. The start of the id is enough. Only a person should run it.
- `replay` re-sends each promoted test to a live daemon and prints its outcome. Give an id for one test, or `--quarter 2026q4` to try other rules.
- `replay` exits 0 only if every test passes, and fails if none is promoted. Unpromoted tests are never replayed.

Tests are saved in `.grudgekeep/bundles`. `import`, `list`, `promote` and `replay` take `--bundles-dir` to use another folder.

## Tests

```sh
uv run pytest
```

- Without a built checkout, tests that need the daemon are skipped.
- Jaeger tests need the v2.23.0 binary in `.grudgekeep/tools/jaeger/`, or in the folder set by `GRUDGEKEEP_JAEGER_DIR`. Otherwise they are skipped.
- No test mocks the daemon.

## License

Apache 2.0. See [LICENSE](LICENSE).
