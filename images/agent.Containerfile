# Agent sandbox for the control arm: toolchains + Claude Code + the MQTT specs.
FROM localhost/mqtt-bench-base:latest
ARG CLAUDE_CODE_VERSION=latest
RUN apt-get update && apt-get install -y --no-install-recommends socat \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} \
    && npm cache clean --force
COPY specs/ /spec/
COPY images/agent/html2text.py /tmp/html2text.py
RUN for f in /spec/*.html; do python3 /tmp/html2text.py "$f" "${f%.html}.txt"; done && rm /tmp/html2text.py
COPY images/agent/entrypoint.sh /usr/local/bin/bench-entrypoint
RUN useradd -m -u 1000 -s /bin/bash agent && mkdir -p /workspace /logs /task /run/bench \
    && chown agent /workspace /logs
ENV HTTPS_PROXY=http://127.0.0.1:3128 HTTP_PROXY=http://127.0.0.1:3128 \
    https_proxy=http://127.0.0.1:3128 http_proxy=http://127.0.0.1:3128 \
    NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1 \
    GOPROXY=off CARGO_NET_OFFLINE=true PIP_NO_INDEX=1
USER agent
WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/bench-entrypoint"]
