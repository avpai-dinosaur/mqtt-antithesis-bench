# Evaluator: base toolchain + Eclipse Mosquitto (pinned) test suite + a
# reference mosquitto build used to calibrate which tests are scoreable.
FROM localhost/mqtt-bench-base:latest
ARG MOSQ_REF=v2.0.22
RUN apt-get update && apt-get install -y --no-install-recommends \
      libssl-dev libcjson-dev uthash-dev python3-psutil \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch ${MOSQ_REF} https://github.com/eclipse-mosquitto/mosquitto.git /opt/mosquitto \
 && cd /opt/mosquitto \
 && make -j"$(nproc)" WITH_DOCS=no WITH_CJSON=yes binary \
 && make -C test/broker/c -j"$(nproc)" WITH_DOCS=no \
 && mkdir -p /opt/ref && cp src/mosquitto /opt/ref/mosquitto \
 && mkdir -p /opt/mosquitto/apps/mosquitto_passwd
# Pristine copy of the suite; each eval run copies it so runs can't interfere.
RUN cp -a /opt/mosquitto/test /opt/mosquitto-test-pristine
COPY eval/ /opt/bench-eval/
RUN useradd -m -u 1000 tester && mkdir -p /work /out && chown tester /work /out
USER tester
ENTRYPOINT ["python3", "-u", "/opt/bench-eval/run_eval.py"]
