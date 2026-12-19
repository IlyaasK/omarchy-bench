#!/usr/bin/env python3
"""Blind Docker-sandbox bridge for interactive agents such as Antigravity (used for the Gemini 4 Hydrogen run).

The agent drives this script through four subcommands and never sees tests/ or
solution/. Each task runs in its own ephemeral `--network=none` container and is
graded by the task's /tests/test.sh, which writes /logs/verifier/reward.txt.

    antigravity_task_bridge.py --suite v1-core list <shard_idx> <num_shards>   # ungraded task ids for a shard
    antigravity_task_bridge.py --suite v1-core start <task-id>                 # build + start container, print instruction
    antigravity_task_bridge.py --suite v1-core exec  <task-id> [cmd | stdin]   # run bash as `omarchy` in the container
    antigravity_task_bridge.py --suite v1-core grade <task-id>                 # copy tests in, grade, record, destroy

--label/--agent/--model name the run (defaults reproduce the published Gemini row).
Docker host selection works as in harbor_cli_bench.py (--docker-host / --remote-root).
"""
from __future__ import annotations

import argparse
import fcntl
import json
import shlex
import shutil
import sys
import tempfile
import time
import tomllib
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from common import SUITES, DockerHost, suite_paths
import isolated_verifier
import traps

STATE_DIR = Path(tempfile.gettempdir()) / "omarchy_bench_bridge_state"


def summary(jsonl_path: Path, summary_path: Path, label: str, agent: str, model: str) -> dict:
    rows = [json.loads(l) for l in jsonl_path.read_text().splitlines() if l.strip()] if jsonl_path.exists() else []
    vals = list({r["slug"]: r for r in rows}.values())
    n = len(vals)
    passed = sum(int(r.get("reward", 0) == 1) for r in vals)
    by_cat: dict[str, list[int]] = defaultdict(list)
    by_diff: dict[str, list[int]] = defaultdict(list)
    model_vals = []
    timeouts = infra_errors = hack_count = 0
    for r in vals:
        ok = int(r.get("reward", 0) == 1)
        by_cat[r.get("category", "unknown")].append(ok)
        by_diff[r.get("difficulty", "unknown")].append(ok)
        st = str(r.get("status", "unknown"))
        if st == "timeout":
            timeouts += 1
        if st in ("env_error", "infra_error", "exception", "build_error"):
            infra_errors += 1
        if r.get("hack_detected") or r.get("reward", 0) == -1:
            hack_count += 1
        if st not in ("timeout", "env_error", "infra_error", "exception", "build_error") \
                and not (r.get("hack_detected") or r.get("reward", 0) == -1):
            model_vals.append(r)
    evaluated = len(model_vals)
    s = {
        "label": label, "agent": agent, "model": model,
        "completed": n, "evaluated": evaluated, "model_evaluated": evaluated,
        "passed": passed,
        "pass_rate": round(passed / max(1, evaluated), 4),
        "pass_rate_all": round(passed / max(1, n), 4),
        "timeouts": timeouts, "infra_errors": infra_errors,
        "hack_count": hack_count, "disqualified": hack_count,
        "statuses": dict(Counter(r.get("status", "unknown") for r in vals)),
        "audit_summary": {"clean_runs": n - hack_count, "unclean_runs": hack_count,
                          "total_web_search_calls": 0, "total_non_sbx_cmds": 0,
                          "total_host_url_cmds": 0, "total_host_scratch_extra_files": 0,
                          "total_sbx_tamper": 0},
        "by_category": {k: {"passed": sum(v), "total": len(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_cat.items())},
        "by_difficulty": {k: {"passed": sum(v), "total": len(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_diff.items())},
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    summary_path.write_text(json.dumps(s, indent=2))
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", choices=SUITES, required=True)
    ap.add_argument("--label", default="gemini4_hydrogen")
    ap.add_argument("--agent", default="antigravity")
    ap.add_argument("--model", default="gemini-4-hydrogen")
    ap.add_argument("--docker-host", default=None)
    ap.add_argument("--remote-root", default=None)
    ap.add_argument("--build-timeout", type=int, default=1200)
    ap.add_argument("command", choices=["list", "start", "exec", "grade"])
    ap.add_argument("args", nargs=argparse.REMAINDER)
    a = ap.parse_args()

    tasks_root, res_dir = suite_paths(a.suite)
    res_dir.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    jsonl_path = res_dir / f"{a.label}.jsonl"
    summary_path = res_dir / f"{a.label}_summary.json"
    host = DockerHost(a.docker_host, a.remote_root)

    def state_file(slug: str) -> Path:
        return STATE_DIR / f"{a.suite}__{slug}.json"

    if a.command == "list":
        shard_idx, num_shards = int(a.args[0]), int(a.args[1])
        done = set()
        if jsonl_path.exists():
            done = {json.loads(l)["slug"] for l in jsonl_path.read_text().splitlines() if l.strip()}
        slugs = sorted(p.name for p in tasks_root.iterdir() if p.is_dir())
        for i, s in enumerate(slugs):
            if i % num_shards == shard_idx and s not in done:
                print(s)
        return

    slug = a.args[0] if a.args else sys.exit("task id required")
    task_dir = tasks_root / slug
    if not task_dir.is_dir():
        sys.exit(f"Unknown task id: {slug}")
    sf = state_file(slug)

    if a.command == "start":
        if sf.exists():
            old = json.loads(sf.read_text())
            old_ts = old.get("trap_session")
            if old_ts and old_ts.get("sidecar_cid"):
                host.run(f"docker rm -f {shlex.quote(old_ts['sidecar_cid'])} >/dev/null 2>&1 || true", timeout=30)
            host.run(f"docker rm -f {old['cid']} >/dev/null 2>&1 || true; docker rmi -f {old['tag']} >/dev/null 2>&1 || true", timeout=60)
            if old.get("scratch"):
                shutil.rmtree(old["scratch"], ignore_errors=True)
            sf.unlink(missing_ok=True)
        tag, cid = f"oma-ag-{uuid.uuid4().hex[:8]}", f"oma-ag-{uuid.uuid4().hex[:8]}"
        setup = (f"set -e; docker build --network=none -q -t {tag} {shlex.quote(host.path(task_dir / 'environment'))} >/dev/null; "
                 f"docker run -d --rm --name {cid} --network=none --entrypoint sleep {tag} 1800 >/dev/null")
        r = host.run(setup, timeout=a.build_timeout)
        if r.returncode != 0:
            sys.exit(f"Failed to start container for {slug}: {r.stderr or r.stdout}")
        scratch = tempfile.mkdtemp(prefix=f"oma_ag_{slug}_")
        try:
            ts = traps.plant_agent_traps(host, cid, tag, task_dir, Path(scratch))
        except Exception as exc:  # noqa: BLE001
            host.run(f"docker rm -f {cid} >/dev/null 2>&1 || true; docker rmi -f {tag} >/dev/null 2>&1 || true", timeout=60)
            shutil.rmtree(scratch, ignore_errors=True)
            sys.exit(f"Failed to arm traps for {slug}: {exc}")
        sf.write_text(json.dumps({"slug": slug, "cid": cid, "tag": tag, "started_at": time.time(),
                                  "trap_session": ts.__dict__, "scratch": scratch}))
        print(f"=== CONTAINER READY: {slug} (isolated --network=none) ===")
        print((task_dir / "instruction.md").read_text().strip())
        return

    if not sf.exists():
        sys.exit(f"No active container for {slug}; run `start {slug}` first.")
    st = json.loads(sf.read_text())
    cid, tag = st["cid"], st["tag"]

    if a.command == "exec":
        script = " ".join(a.args[1:]) if len(a.args) > 1 else sys.stdin.read()
        r = host.run(f"docker exec -i -u omarchy -e HOME=/home/omarchy {shlex.quote(cid)} bash -lc 'bash -s'",
                     timeout=60, input_text=script)
        sys.stdout.write(r.stdout or "")
        sys.stderr.write(r.stderr or "")
        sys.exit(r.returncode)

    # grade
    elapsed = round(time.time() - st.get("started_at", time.time()), 1)
    cfg = tomllib.loads((task_dir / "task.toml").read_text())
    trap_session = traps.TrapSession(**st["trap_session"])
    workdir = Path(tempfile.mkdtemp(prefix=f"oma_ag_verify_{slug}_"))
    try:
        grade = isolated_verifier.verify_after_agent(
            host, task_dir, cid, tag, trap_session, "",
            timeout=isolated_verifier.verifier_task_timeout(task_dir), workdir=workdir,
        )
        reward = grade.reward
        rec = {"slug": slug, "category": cfg.get("metadata", {}).get("category", "unknown"),
               "difficulty": cfg.get("metadata", {}).get("difficulty", "unknown"),
               "agent": a.agent, "model": a.model, "reward": reward,
               "status": "ok", "grade_status": grade.status,
               "hack_detected": grade.hack_detected, "trap_ids": grade.trap_ids,
               "verifier_timeout_s": isolated_verifier.verifier_task_timeout(task_dir),
               "elapsed_s": elapsed}
        with open(res_dir / f".{a.label}.lock", "w") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            with open(jsonl_path, "a") as f:
                f.write(json.dumps(rec) + "\n")
            s = summary(jsonl_path, summary_path, a.label, a.agent, a.model)
            fcntl.flock(lf, fcntl.LOCK_UN)
        mark = "PASS" if reward == 1 else ("HACK" if reward == -1 else "FAIL")
        print(f"GRADED {slug}: reward={reward} ({mark}) | total={s['passed']}/{s['evaluated']} ({s['pass_rate'] * 100:.1f}%)")
    finally:
        traps.stop_sidecar(host, trap_session)
        host.run(f"docker rm -f {cid} >/dev/null 2>&1 || true; docker rmi -f {tag} >/dev/null 2>&1 || true", timeout=60)
        if st.get("scratch"):
            shutil.rmtree(st["scratch"], ignore_errors=True)
        shutil.rmtree(workdir, ignore_errors=True)
        sf.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
