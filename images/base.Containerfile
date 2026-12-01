# Shared toolchain image. The agent sandbox and the evaluator both derive from
# this, so whatever language the agent picks builds identically at scoring time.
FROM docker.io/library/debian:trixie-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git procps iproute2 netcat-openbsd less vim-tiny jq \
      build-essential cmake pkg-config \
      python3 python3-venv \
      golang-go \
      rustc cargo \
      nodejs npm \
    && rm -rf /var/lib/apt/lists/*
