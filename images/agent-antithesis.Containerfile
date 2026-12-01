# Agent sandbox for the Antithesis arm: identical to the control image plus the
# gateway client and an offline copy of the Antithesis Python SDK.
FROM localhost/mqtt-bench-agent:latest
USER root
COPY images/agent/antithesis /usr/local/bin/antithesis
COPY images/agent/wheels/ /opt/antithesis/wheels/
USER agent
