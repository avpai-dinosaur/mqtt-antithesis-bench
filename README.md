# mqtt-antithesis-bench

Does giving a coding agent **Antithesis** make it build a better MQTT broker?

The agent (Claude Code, headless) implements an MQTT v3.1/3.1.1/5.0 broker from
the OASIS specs alone. There are two arms, and they differ in exactly one thing:

| | control | antithesis |
|---|---|---|
| Specs, contract, toolchains, model, budget, CPU/RAM | same | same |
| Can run its broker and its own tests in the sandbox | yes | yes |
| `antithesis` command (build, validate, launch, results, docs) | – | yes |
| Prompt | `task/PROMPT.md` | the same, plus `task/PROMPT-antithesis.md` |

**Measure:** how many tests from the broker test suite of **Eclipse Mosquitto
v2.0.22** pass and fail against each implementation.

## Why Mosquitto

- It is the most widely deployed open-source broker, and its suite was written
  against real bug reports.
- The suite is black-box: each test starts `../../src/mosquitto` and talks to it
  over TCP with byte-exact packet checks. Any executable with the same command
  line can stand in for it, so no shims are needed in the tests.
- It has 1,486 message-sequence cases (`data/*.json`) plus about 200 scenario
  scripts.

### The API the tests need

`task/CONTRACT.md` is given to both agents. It specifies:

- `./build.sh` followed by `./mosquitto`;
- the `-v`, `-p PORT` and `-c FILE` flags;
- the subset of `mosquitto.conf` that the tests use;
- exit with status 0 on SIGTERM;
- the implementation-defined behaviour the tests check byte for byte, such as
  the order of v5 CONNACK properties, reason-code choices and default limits.

The contract was mined from the suite and Mosquitto's source. It is written as a
product spec and does not leak test cases.

### Scope

The categories below are Mosquitto product features, not MQTT, so they are
excluded from the score (`eval/scope.json`). They are still run, and they appear
under `everything` in `results.json`.

| prefix | feature |
|---|---|
| 06 | bridges |
| 08 | TLS/PSK |
| 09 | plugins, ACL and password files (a few tests in categories 01 and 04 still use these files; the contract covers them) |
| 10 | mount points |
| 14 | dynamic security |

### Calibration

Run `./bench calibrate`. Results are in `calibration/`.

| subject | in-scope | scripts | sequences |
|---|---|---|---|
| real Mosquitto 2.0.22 | **1593/1593** | 107/107 | 1486/1486 |
| null broker (accepts, then closes the connection) | 105/1593 | 3/107 | 102/1486 |

The null broker is the floor. Some malformed-input tests only check that the
broker disconnects.

## Sandbox and isolation

- **Agent container:** `--network none`.
  - The only route out is a host-side **allowlisting CONNECT proxy**, reached
    through a bind-mounted unix socket that socat bridges to
    `127.0.0.1:3128` inside the container.
  - Claude Code's server-side `WebSearch` and its `WebFetch` are disabled in both arms,
    because they could get around the proxy.
  - Only `api.anthropic.com:443` is allowed. Everything else, including package
    registries and GitHub, is refused and logged to `logs/egress.jsonl`.
- **Antithesis gateway** (`harness/antithesis_gateway.py`): a host process on a
  second unix socket. The API key never enters the sandbox. The gateway:
  - builds the agent's `antithesis/images/*.Containerfile` with
    `podman build --network none`;
  - runs `snouty validate` on a copy of the compose file whose networks are
    forced to `internal`;
  - runs `snouty launch` with a cap on launches (`--max-launches`, default 6)
    and on compute hours (`--max-compute-hours`, default 24, about 30 minutes);
  - proxies `snouty runs …` only for run IDs this arm launched;
  - serves `snouty docs`.

  Every call is logged to `logs/antithesis-gateway.jsonl`.
- **Scoring** runs in a separate container with `--network none`. The reference
  Mosquitto binary and source are masked with tmpfs, so an implementation can't
  exec the real thing.

## Usage

```bash
./bench build                      # images: base toolchains, eval, agent, agent-antithesis
./bench calibrate                  # expect 1593/1593

export CLAUDE_CODE_OAUTH_TOKEN=...  # or ANTHROPIC_API_KEY
export ANTITHESIS_TENANT=... ANTITHESIS_API_KEY=...   # for the antithesis arm (check: snouty doctor)

./bench pair --name trial1 --budget 4h        # both arms at once, then score and report
./bench report trial1 trial2 trial3           # aggregate over repeats (do several; LLM runs are noisy)

./bench run --arm control --name x            # a single arm
./bench run --arm antithesis --name y --mock-antithesis --budget 10m   # plumbing test, no tenant needed
./bench eval path/to/impl                     # score any directory that follows the contract
```

Options: `--model` (default `claude-opus-5-5`), `--budget` (wall clock, default
4h), `--cpus`/`--memory` (default 4 and 8g, the same for both arms),
`--max-launches`, `--max-compute-hours`, and `--allow host:443` (extra egress
for both arms).

## Outputs

Each run writes to `runs/<name>/<arm>/`:

| path | contents |
|---|---|
| `workspace/` | the live workspace |
| `final/` | the snapshot that was scored |
| `logs/transcript.jsonl` | Claude Code stream-json transcript |
| `logs/egress.jsonl` | proxy log |
| `logs/antithesis-*.json*` | gateway logs |
| `eval/results.json` | one record per test: id, category, in-scope flag, pass/fail, output tail |
| `eval/msg_sequence_test.log` | sequence suite output |
| `meta.json` | model, image IDs, time, turns, cost, tool-call counts, Antithesis launches, score |

`runs/<name>/report.md` holds per-arm scores, a per-category breakdown, and
the tests that pass in one arm but not the other.

## Caveats

- **Contract fidelity bounds the absolute scores.** Wherever the contract misses
  a Mosquitto-specific detail, both arms lose equally. The comparison stays
  fair, but the absolute numbers understate conformance.
- **One pair proves little.** Run several pairs and compare the distributions.
- **The Antithesis arm pays wall-clock time for runs** out of the same budget.
  That is deliberate, since it is the real trade-off, but you can raise
  `--budget` if you want to measure Antithesis "at its best".
- **Unverified without a tenant:** the real `snouty launch` and `snouty runs`
  paths. Build, validate and mock launch are tested. Run `snouty doctor`
  before the first real pair.
