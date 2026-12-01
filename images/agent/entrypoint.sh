#!/bin/bash
# Runs inside the sandbox (network: none). The only egress is the host's
# allowlisting proxy, reached through a bind-mounted unix socket.
set -u
socat TCP-LISTEN:3128,bind=127.0.0.1,fork,reuseaddr UNIX-CONNECT:/run/bench/proxy.sock &
sleep 0.5
cd /workspace
PROMPT=$(cat /task/PROMPT.md)
exec timeout --signal=TERM --kill-after=60 "${BENCH_BUDGET:-4h}" \
  claude -p "$PROMPT" \
    --model "${BENCH_MODEL}" \
    --dangerously-skip-permissions \
    --disallowedTools "WebSearch,WebFetch" \
    --output-format stream-json --verbose \
    > /logs/transcript.jsonl 2> /logs/claude.stderr
