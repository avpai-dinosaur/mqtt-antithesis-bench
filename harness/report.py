"""Compare control vs antithesis arms across one or more paired runs."""
import json
import os
import statistics

ARMS = ("control", "antithesis")


def _load(runs_dir, name, arm):
    rd = os.path.join(runs_dir, name, arm)
    res = os.path.join(rd, "eval", "results.json")
    meta = os.path.join(rd, "meta.json")
    if not os.path.exists(res):
        return None
    return {"results": json.load(open(res)),
            "meta": json.load(open(meta)) if os.path.exists(meta) else {}}


def _cnt(c):
    return f"{c['pass']}/{c['total']} ({100.0 * c['pass'] / c['total']:.1f}%)" if c["total"] else "-"


def write_report(names, runs_dir):
    data = {n: {arm: _load(runs_dir, n, arm) for arm in ARMS} for n in names}
    L = ["# MQTT broker benchmark: control vs Antithesis", ""]
    L += ["Score = tests from Eclipse Mosquitto v2.0.22's broker suite that pass, counting only "
          "tests in scope for the contract (reference Mosquitto passes 100% of them). "
          "Scripts are whole test programs; sequences are the byte-level message-sequence cases.", ""]

    L += ["## Per run", "",
          "| run | arm | build | in-scope pass | scripts | sequences | agent time | turns | cost $ | Antithesis launches |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    per_arm = {arm: [] for arm in ARMS}
    for n in names:
        for arm in ARMS:
            d = data[n][arm]
            if d is None:
                L.append(f"| {n} | {arm} | (missing) | | | | | | | |")
                continue
            s = d["results"]["summary"]["in_scope"]
            m = d["meta"]
            tr = m.get("transcript", {})
            per_arm[arm].append(s["all"]["pass"])
            L.append(f"| {n} | {arm} | {d['results']['build']['status']} | {_cnt(s['all'])} | "
                     f"{_cnt(s['scripts'])} | {_cnt(s['sequences'])} | "
                     f"{m.get('agent_seconds', 0) // 60} min | {tr.get('num_turns', '?')} | "
                     f"{tr.get('total_cost_usd', '?')} | "
                     f"{len(m.get('antithesis_launches') or []) if arm == 'antithesis' else '-'} |")
    L.append("")

    if len(names) > 1:
        L += ["## Aggregate (in-scope tests passed)", "", "| arm | n | mean | median | min | max |",
              "|---|---|---|---|---|---|"]
        for arm in ARMS:
            v = per_arm[arm]
            if v:
                L.append(f"| {arm} | {len(v)} | {statistics.mean(v):.1f} | {statistics.median(v)} | "
                         f"{min(v)} | {max(v)} |")
        L.append("")

    # Category breakdown, summed across runs.
    cats = {}
    for n in names:
        for arm in ARMS:
            d = data[n][arm]
            if not d:
                continue
            for cat, c in d["results"]["summary"]["by_category"].items():
                x = cats.setdefault(cat, {a: {"pass": 0, "total": 0} for a in ARMS})[arm]
                x["pass"] += c["pass"]
                x["total"] += c["total"]
    L += ["## By category (summed over runs)", "", "| category | control | antithesis |", "|---|---|---|"]
    for cat in sorted(cats):
        L.append(f"| {cat} | {_cnt(cats[cat]['control'])} | {_cnt(cats[cat]['antithesis'])} |")
    L.append("")

    # Tests whose outcome differs between arms (per run).
    for n in names:
        c, t = data[n]["control"], data[n]["antithesis"]
        if not (c and t):
            continue
        cs = {r["id"]: r["status"] for r in c["results"]["results"] if r["in_scope"]}
        ts = {r["id"]: r["status"] for r in t["results"]["results"] if r["in_scope"]}
        only_t = sorted(k for k in cs if ts.get(k) == "pass" and cs[k] != "pass")
        only_c = sorted(k for k in cs if cs[k] == "pass" and ts.get(k) != "pass")
        L += [f"## {n}: tests that differ", "",
              f"Pass only with Antithesis ({len(only_t)}), pass only in control ({len(only_c)}).", ""]
        for title, lst in (("Only Antithesis passes", only_t), ("Only control passes", only_c)):
            if lst:
                L.append(f"<details><summary>{title} ({len(lst)})</summary>\n")
                L += [f"- `{x}`" for x in lst]
                L.append("\n</details>\n")

    text = "\n".join(L) + "\n"
    out = os.path.join(runs_dir, names[0], "report.md") if len(names) == 1 else \
        os.path.join(runs_dir, "report-" + "+".join(names) + ".md")
    with open(out, "w") as f:
        f.write(text)
    with open(out[:-3] + ".json", "w") as f:
        json.dump({n: {arm: (data[n][arm] or {}).get("results", {}).get("summary") for arm in ARMS}
                   for n in names}, f, indent=1)
    return text + f"\n(written to {out})"
