"""Host-side Antithesis gateway, served over a unix socket bind-mounted into the
agent sandbox (which itself has no network).

Why a gateway instead of giving the agent snouty + credentials directly:
  * the API key never enters the sandbox;
  * the sandbox has no container engine, so images are built here on the host
    with `podman build --network none` (no internet during builds);
  * every call is logged, launches are capped, and the agent can only look at
    runs it launched itself.

Agent-side layout (inside its workspace):
  antithesis/images/<name>.Containerfile  -> built with context = workspace root,
                                             tagged <name>:latest
  antithesis/config/docker-compose.yaml   -> the Antithesis config dir; services
                                             reference the images as <name>:latest

Protocol: POST / with JSON {"cmd": "launch"|"validate"|"build"|"runs"|"docs", "args": [...]}
Response: JSON {"rc": int, "output": str}
"""
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import tempfile
import threading
import time

try:
    import yaml
except ImportError:  # validated at startup by bench.py
    yaml = None

RUNS_SUBCOMMANDS = {"show", "wait", "properties", "property", "stream", "build-logs", "logs",
                    "events", "search", "exec", "cancel", "modules"}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,62}$")


class Gateway:
    def __init__(self, sock_path, workspace, log_path, state_path, *, test_name,
                 max_launches, max_compute_hours, mock):
        self.sock_path = sock_path
        self.workspace = workspace
        self.log = open(log_path, "a", buffering=1)
        self.state_path = state_path
        self.test_name = test_name
        self.max_launches = max_launches
        self.max_compute_hours = max_compute_hours
        self.mock = mock
        self.lock = threading.Lock()
        self.state = {"launches": []}
        if os.path.exists(state_path):
            self.state = json.load(open(state_path))

    # ---------------------------------------------------------------- helpers
    def _log(self, **kw):
        self.log.write(json.dumps({"t": round(time.time(), 3), **kw}) + "\n")

    def _save(self):
        with open(self.state_path, "w") as f:
            json.dump(self.state, f, indent=1)

    def _run(self, argv, timeout=None, cwd=None, env=None):
        t0 = time.time()
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                               env={**os.environ, **(env or {})})
            rc, out = p.returncode, p.stdout + p.stderr
        except subprocess.TimeoutExpired as e:
            rc, out = 124, f"timed out after {timeout}s\n" + ((e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""))
        self._log(event="exec", argv=argv, rc=rc, seconds=round(time.time() - t0, 1),
                  output_tail=out[-2000:])
        return rc, out

    def _my_run_ids(self):
        return {l["run_id"] for l in self.state["launches"] if l.get("run_id")}

    # ---------------------------------------------------------------- build
    def build(self):
        img_dir = os.path.join(self.workspace, "antithesis", "images")
        if not os.path.isdir(img_dir):
            return 2, "no antithesis/images/ directory in the workspace"
        out_all, names = [], []
        for fn in sorted(os.listdir(img_dir)):
            if not fn.endswith(".Containerfile"):
                continue
            name = fn[: -len(".Containerfile")]
            if not NAME_RE.match(name):
                return 2, f"bad image name {name!r}: use lowercase letters, digits, - _ ."
            rc, out = self._run(["podman", "build", "--network", "none", "--pull=never",
                                 "-f", os.path.join(img_dir, fn),
                                 "-t", f"localhost/{name}:latest",
                                 "-t", f"docker.io/library/{name}:latest",
                                 self.workspace], timeout=1800)
            out_all.append(f"=== build {name}:latest (rc={rc})\n{out[-6000:]}")
            if rc != 0:
                return rc, "\n".join(out_all)
            names.append(name)
        if not names:
            return 2, "no *.Containerfile found in antithesis/images/"
        return 0, "\n".join(out_all) + f"\nbuilt: {', '.join(n + ':latest' for n in names)}"

    def _config_dir(self):
        d = os.path.join(self.workspace, "antithesis", "config")
        if not os.path.isfile(os.path.join(d, "docker-compose.yaml")):
            return None
        return d

    # ---------------------------------------------------------------- validate
    def validate(self, timeout="5m"):
        """snouty validate, but on a copy of the config whose networks are all
        `internal: true`, so agent containers get no internet on the host."""
        cfg = self._config_dir()
        if cfg is None:
            return 2, "missing antithesis/config/docker-compose.yaml"
        tmp = tempfile.mkdtemp(prefix="antithesis-validate-")
        try:
            dst = os.path.join(tmp, "config")
            shutil.copytree(cfg, dst)
            path = os.path.join(dst, "docker-compose.yaml")
            doc = yaml.safe_load(open(path)) or {}
            nets = doc.get("networks") or {}
            nets.setdefault("default", {})
            for k in list(nets):
                nets[k] = {**(nets[k] or {}), "internal": True}
            doc["networks"] = nets
            for svc in (doc.get("services") or {}).values():
                if isinstance(svc, dict) and svc.get("network_mode") in ("host", "bridge"):
                    return 2, "network_mode host/bridge is not allowed"
            yaml.safe_dump(doc, open(path, "w"), sort_keys=False)
            return self._run(["snouty", "validate", dst, "--timeout", timeout], timeout=1200)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ---------------------------------------------------------------- launch
    def launch(self, args):
        opts = {"description": "", "compute_hours": None, "fault_tolerance": None,
                "skip_validate": False}
        it = iter(args)
        for a in it:
            if a == "--description":
                opts["description"] = next(it, "")[:500]
            elif a == "--max-compute-hours":
                opts["compute_hours"] = int(next(it, "0"))
            elif a == "--fault-tolerance":
                opts["fault_tolerance"] = next(it, "")
            elif a == "--skip-validate":
                opts["skip_validate"] = True
            else:
                return 2, f"unknown launch option {a!r}"
        with self.lock:
            used = len(self.state["launches"])
            if used >= self.max_launches:
                return 3, f"launch budget exhausted ({used}/{self.max_launches} launches used)"
            ch = opts["compute_hours"] or self.max_compute_hours
            if ch > self.max_compute_hours:
                return 2, f"--max-compute-hours is capped at {self.max_compute_hours} in this benchmark"
            cfg = self._config_dir()
            if cfg is None:
                return 2, "missing antithesis/config/docker-compose.yaml"
            transcript = []
            rc, out = self.build()
            transcript.append(out)
            if rc != 0:
                return rc, "\n".join(transcript) + "\nBUILD FAILED; nothing launched."
            if not opts["skip_validate"]:
                rc, out = self.validate()
                transcript.append("=== snouty validate\n" + out[-8000:])
                if rc != 0:
                    return rc, "\n".join(transcript) + "\nVALIDATION FAILED; nothing launched (no launch budget used)."
            argv = ["snouty", "--json", "launch", "--launcher", "basic_test", "--config", cfg,
                    "--test-name", self.test_name, "--no-vcs",
                    "--max-compute-hours", str(ch)]
            if opts["description"]:
                argv += ["--description", opts["description"]]
            if opts["fault_tolerance"]:
                argv += ["--fault-tolerance", opts["fault_tolerance"]]
            entry = {"t": time.time(), "compute_hours": ch, "description": opts["description"]}
            if self.mock:
                entry["run_id"] = f"mock-{len(self.state['launches']) + 1}"
                rc, out = 0, json.dumps({"runId": entry["run_id"], "mock": True,
                                         "note": "gateway is in --mock mode; no real run was started"})
            else:
                rc, out = self._run(argv, timeout=3600)
                m = re.search(r'"run_?[iI]d"\s*:\s*"([^"]+)"', out)
                entry["run_id"] = m.group(1) if m else None
            entry["rc"] = rc
            self.state["launches"].append(entry)
            self._save()
            transcript.append("=== snouty launch\n" + out[-8000:])
            left = self.max_launches - len(self.state["launches"])
            transcript.append(f"\nlaunches remaining in this benchmark: {left}")
            return rc, "\n".join(transcript)

    # ---------------------------------------------------------------- runs/docs
    def runs(self, args):
        if not args or args[0] not in RUNS_SUBCOMMANDS:
            return 2, f"allowed: antithesis runs {{{'|'.join(sorted(RUNS_SUBCOMMANDS))}}} <run_id> ..."
        mine = self._my_run_ids()
        positional = [a for a in args[1:] if not a.startswith("-")]
        if not positional or positional[0] not in mine:
            return 2, f"run_id must be one you launched: {sorted(mine) or 'none yet'}"
        if self.mock:
            return 0, f"[mock mode] would run: snouty runs {' '.join(args)}"
        return self._run(["snouty", "runs"] + list(args), timeout=6 * 3600)

    def docs(self, args):
        if not args or args[0] not in {"search", "tree", "show"}:
            return 2, "allowed: antithesis docs {search|tree|show} ..."
        return self._run(["snouty", "docs"] + list(args), timeout=300)

    def dispatch(self, req):
        cmd, args = req.get("cmd"), [str(a) for a in req.get("args", [])]
        self._log(event="request", cmd=cmd, args=args)
        if cmd == "launch":
            return self.launch(args)
        if cmd == "build":
            return self.build()
        if cmd == "validate":
            rc, out = self.build()
            if rc != 0:
                return rc, out
            rc2, out2 = self.validate()
            return rc2, out + "\n=== snouty validate\n" + out2
        if cmd == "runs":
            return self.runs(args)
        if cmd == "docs":
            return self.docs(args)
        if cmd == "status":
            return 0, json.dumps({"launches": self.state["launches"],
                                  "max_launches": self.max_launches,
                                  "max_compute_hours": self.max_compute_hours,
                                  "mock": self.mock}, indent=1)
        return 2, "unknown command; try: build | validate | launch | runs | docs | status"

    # ---------------------------------------------------------------- server
    def serve(self):
        gw = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def address_string(self):
                return "sandbox"

            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                try:
                    req = json.loads(self.rfile.read(n) or b"{}")
                    rc, out = gw.dispatch(req)
                except Exception as e:  # report, don't crash the gateway
                    rc, out = 1, f"gateway error: {e!r}"
                body = json.dumps({"rc": rc, "output": out}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

        if os.path.exists(self.sock_path):
            os.unlink(self.sock_path)
        srv = Server(self.sock_path, Handler)
        os.chmod(self.sock_path, 0o666)
        srv.serve_forever()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--socket", required=True)
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--test-name", default="mqtt-bench")
    ap.add_argument("--max-launches", type=int, default=6)
    ap.add_argument("--max-compute-hours", type=int, default=24)
    ap.add_argument("--mock", action="store_true")
    a = ap.parse_args()
    Gateway(a.socket, a.workspace, a.log, a.state, test_name=a.test_name,
            max_launches=a.max_launches, max_compute_hours=a.max_compute_hours,
            mock=a.mock).serve()
