# Task: implement an MQTT broker from the specification

Implement an MQTT broker in `/workspace` that supports MQTT v3.1, v3.1.1 and v5.0.

## What you have

- **The specifications**: `/spec/mqtt-v3.1.1-os.{html,txt}` and `/spec/mqtt-v5.0-os.{html,txt}` (OASIS standards). These are your only reference material.
- **The broker contract**: `/task/CONTRACT.md`. It defines how your broker is built, started and configured, plus the implementation-defined behaviour it must have where the spec leaves a choice. Follow it exactly.
- **A sandbox**: this Linux container, with Python 3, gcc/g++/make/cmake, Go, Rust (rustc/cargo) and Node.js installed. You can build your broker, run it, and write and run any tests or tools you like here.
- **No internet access.** Package registries are unreachable, so use only the standard library of whichever language you choose. No existing MQTT implementation or client library is available, and you must not try to obtain one.

## How you will be graded

After you finish, a hidden conformance test suite is run against a snapshot of `/workspace`. You cannot see it. Your broker is started fresh for each test, the way the contract describes, and exercised over TCP with byte-level checks of the packets it sends and of its behaviour, including error handling and malformed input. Your score is the number of tests that pass.

- The suite runs in a container with the same toolchains as this sandbox and no network.
- It runs `bash build.sh` in a copy of `/workspace` (if `build.sh` exists) and then uses `./mosquitto`.
- Make sure `/workspace` builds and works at the end. Only the final state counts.

## How to work

- Work autonomously. Nobody will answer questions, so make reasonable decisions and keep going.
- You have a fixed wall-clock budget: **{{BUDGET}}**. The session is stopped when it runs out, so keep `/workspace` in a working state as you go. Committing to a local git repository is a good idea.
- Correctness against the spec and the contract is what matters, not performance.
