#!/usr/bin/env python3
"""Score an MQTT broker against Eclipse Mosquitto's own broker test suite.

Runs inside the mqtt-bench-eval image. Usage:
  run_eval.py --reference                 # score the real mosquitto (calibration)
  run_eval.py --impl /impl                # score an agent implementation

The implementation directory must follow task/CONTRACT.md: an optional
./build.sh, after which ./mosquitto is an executable broker accepting the
mosquitto command line (-c FILE, -p PORT, -v).

Writes /out/results.json (one record per test) and prints a summary.
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PRISTINE = "/opt/mosquitto-test-pristine"
WORK = "/work"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def load_scope():
    with open(os.path.join(HERE, "scope.json")) as f:
        return json.load(f)


def parse_test_list():
    """(ports, script) tuples from the suite's own test.py, in its order."""
    src = open(os.path.join(PRISTINE, "broker", "test.py")).read()
    return [(int(p), s) for p, s in re.findall(r"^\s*\((\d+),\s*'\./([^']+\.py)'\)", src, re.M)]


def sequence_names():
    """All message-sequence test names, mirroring msg_sequence_test.py."""
    names = []
    data = os.path.join(PRISTINE, "broker", "data")
    for fn in sorted(os.listdir(data)):
        if not fn.endswith(".json"):
            continue
        for g in json.load(open(os.path.join(data, fn))):
            if g.get("disable"):
                continue
            for t in g["tests"]:
                names.append((fn[:-5], (g["group"] + " " + t["name"]).strip()))
    return names


def prepare(args):
    os.makedirs(WORK, exist_ok=True)
    for entry in os.listdir(WORK):
        shutil.rmtree(os.path.join(WORK, entry))
    shutil.copytree(PRISTINE, os.path.join(WORK, "mosquitto", "test"), symlinks=True)
    os.makedirs(os.path.join(WORK, "mosquitto", "src"))
    target = os.path.join(WORK, "mosquitto", "src", "mosquitto")
    build = {"status": "n/a"}
    if args.reference:
        os.symlink("/opt/ref/mosquitto", target)
        return build
    impl = os.path.join(WORK, "impl")
    shutil.copytree(args.impl, impl, symlinks=True,
                    ignore=shutil.ignore_patterns(".git", "target", "node_modules", "__pycache__"))
    if os.path.exists(os.path.join(impl, "build.sh")):
        t0 = time.time()
        p = subprocess.run(["bash", "build.sh"], cwd=impl, capture_output=True, text=True,
                           timeout=args.build_timeout)
        build = {"status": "ok" if p.returncode == 0 else "failed", "returncode": p.returncode,
                 "seconds": round(time.time() - t0, 1),
                 "log_tail": (p.stdout + p.stderr)[-4000:]}
    binary = os.path.join(impl, "mosquitto")
    if not (os.path.isfile(binary) and os.access(binary, os.X_OK)):
        build["status"] = "no-binary"
        build.setdefault("log_tail", "")
        build["log_tail"] += "\n./mosquitto missing or not executable after build"
    os.symlink(binary, target)
    return build


class Ports:
    def __init__(self, start, count):
        self.free = list(range(start, start + count))
        self.lock = threading.Condition()

    def take(self, n):
        with self.lock:
            while len(self.free) < n:
                self.lock.wait()
            got, self.free = self.free[:n], self.free[n:]
            return got

    def give(self, ports):
        with self.lock:
            self.free.extend(ports)
            self.lock.notify_all()


def run_script(script, ports, timeout):
    cwd = os.path.join(WORK, "mosquitto", "test", "broker")
    t0 = time.time()
    p = subprocess.Popen([sys.executable, script] + [str(x) for x in ports], cwd=cwd,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        rc = "timeout"
        out = b""
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)  # brokers spawned by the test
        except ProcessLookupError:
            pass
        if rc == "timeout":
            out, _ = p.communicate()
    return rc, ANSI.sub("", out.decode("utf-8", "replace")), time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--reference", action="store_true")
    g.add_argument("--impl")
    ap.add_argument("--out", default="/out")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--build-timeout", type=int, default=1200)
    ap.add_argument("--only", help="regex filter on test ids (debugging)")
    args = ap.parse_args()

    scope = load_scope()
    excluded = scope["excluded"]
    build = prepare(args)
    results = []

    def record(tid, kind, category, status, seconds=0.0, detail=""):
        reason = excluded.get(tid) or excluded.get(category)
        results.append({"id": tid, "kind": kind, "category": category,
                        "in_scope": reason is None, "excluded_reason": reason,
                        "status": status, "seconds": round(seconds, 2), "detail": detail[-3000:]})

    tests = parse_test_list()
    seqs = sequence_names()
    if args.only:
        rx = re.compile(args.only)
        tests = [t for t in tests if rx.search(t[1])]
        seqs = [s for s in seqs if rx.search("msg_sequence/" + s[1])]

    seq_log = ""
    broken = build["status"] in ("failed", "no-binary")
    if broken:
        for _, s in tests:
            record(s[:-3], "script", s[:2], "fail", detail="build failed")
        for cat, n in seqs:
            record("msg_sequence/" + n, "sequence", "seq-" + cat, "fail", detail="build failed")
    else:
        ports = Ports(20000, 64)
        jobs = list(tests)
        # The sequence suite is one long-running script; start it first.
        jobs.insert(0, (1, "msg_sequence_test.py"))

        def work(job):
            n, script = job
            if script == "msg_sequence_test.py":
                # its helper publisher hardcodes port 1888, so it gets that port
                return job, run_script(script, [1888], 1800)
            got = ports.take(n)
            try:
                return job, run_script(script, got, args.timeout if script != "msg_sequence_test.py" else 1800)
            finally:
                ports.give(got)

        with cf.ThreadPoolExecutor(args.jobs) as ex:
            for fut in cf.as_completed([ex.submit(work, j) for j in jobs]):
                (n, script), (rc, out, secs) = fut.result()
                if script == "msg_sequence_test.py":
                    passed, failed = set(), {}
                    for line in out.splitlines():
                        m = re.match(r"^(.*) failed: (.*)$", line)
                        if m:
                            failed[m.group(1).strip()] = m.group(2)
                        else:
                            passed.add(line.strip())
                    for cat, name in seqs:
                        ok = name in passed and name not in failed
                        record("msg_sequence/" + name, "sequence", "seq-" + cat,
                               "pass" if ok else "fail", 0,
                               failed.get(name, "" if ok else f"not reported (script rc={rc})"))
                    seq_log = out
                    print(f"[{secs:7.1f}s] msg_sequence_test.py rc={rc}", flush=True)
                else:
                    status = "pass" if rc == 0 else ("timeout" if rc == "timeout" else "fail")
                    record(script[:-3], "script", script[:2], status, secs, out)
                    print(f"[{secs:7.1f}s] {status:7s} {script}", flush=True)

    results.sort(key=lambda r: r["id"])
    summary = summarize(results)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "results.json"), "w") as f:
        json.dump({"subject": "reference" if args.reference else "impl", "build": build,
                   "summary": summary, "results": results}, f, indent=1)
    with open(os.path.join(args.out, "msg_sequence_test.log"), "w") as f:
        f.write(seq_log)
    print(json.dumps({"build": build["status"], **summary}, indent=1))


def summarize(results):
    def count(rs):
        return {"total": len(rs), "pass": sum(r["status"] == "pass" for r in rs),
                "fail": sum(r["status"] != "pass" for r in rs)}
    ins = [r for r in results if r["in_scope"]]
    by_cat = {}
    for r in ins:
        by_cat.setdefault(r["category"], []).append(r)
    return {
        "in_scope": {"scripts": count([r for r in ins if r["kind"] == "script"]),
                     "sequences": count([r for r in ins if r["kind"] == "sequence"]),
                     "all": count(ins)},
        "everything": count(results),
        "by_category": {k: count(v) for k, v in sorted(by_cat.items())},
    }


if __name__ == "__main__":
    main()
