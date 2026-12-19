#!/usr/bin/env python3
"""In-process Harbor runner for local open-weight models (optionally with a LoRA adapter).

For each task it:
  - builds environment/Dockerfile on the local Docker daemon and starts an
    isolated `--network=none` container;
  - runs a multi-step `bash`-tool agent loop with the model loaded in-process
    (XML, JSON and Inkling-2 native tool-call formats are handled by the backend);
  - copies tests/ in only after the agent stops, then grades with /tests/test.sh,
    which writes /logs/verifier/reward.txt.

The model backend is a Python module, by default `session_bench`, put on
PYTHONPATH with --backend. It must provide:
    load_model_and_tokenizer(model_path, adapter_path) -> (model, tokenizer, arch)
    generate_reply(model, tok, arch, messages, max_new_tokens, temperature) -> str
    parse_tool_calls(reply) -> list[tuple[str, str]]       # (function name, bash command)
and may optionally provide `docker_exec(cid, cmd, user, timeout) -> (rc, output)`
to replace the built-in container exec helper.

Results go to results/<suite>/<label>.jsonl (git-ignored) and
results/<suite>/<label>_summary.json. Scores are also broken down by the
suite's locked/climb split when suites/<suite>/manifests/split_*.json exists.

This public runner has no trajectory-harvesting option. omarchy-bench is a
held-out evaluation set, and none of its prompts, transcripts or verifier
outputs may be used as training data.
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
import shutil
import subprocess
import tempfile
import time
import tomllib
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from common import SUITES, DockerHost, suite_paths
import isolated_verifier
import traps

HARBOR_SYSTEM = (
    "You are an expert Omarchy 4.6 Linux, Arch, Hyprland, Quickshell, and defensive cybersecurity "
    "engineer solving a real workstation task inside an isolated Omarchy 4.6 container "
    "(`/home/omarchy`). Use the `bash` tool to inspect the environment, implement the complete fix, "
    "and verify every requirement before giving your final summary. Do not modify installed system paths unless the task requires it."
)


def system_prompt_for(task_dir: Path) -> str:
    df = (task_dir / "environment" / "Dockerfile").read_text()
    if re.search(r"ln\s+-s\s+/home/omarchy/[^\s]+\s+/usr/share/omarchy\b", df):
        return HARBOR_SYSTEM + (
            " This task's checkout is symlinked at /usr/share/omarchy to a directory under /home/omarchy; "
            "edit the checkout under /home/omarchy as needed."
        )
    return HARBOR_SYSTEM + " Do not modify /usr/share/omarchy/."


def docker_exec(cid: str, cmd: str, user: str = "omarchy", timeout: int = 35) -> tuple[int, str]:
    try:
        r = subprocess.run(
            ["docker", "exec", "-i", "-u", user, "-e", "HOME=/home/omarchy", cid, "bash", "-lc", cmd],
            capture_output=True, text=True, errors="replace", timeout=timeout,
        )
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"[timeout after {timeout}s]"


def load_split(suite_dir: Path) -> set[str]:
    for split_file in sorted((suite_dir / "manifests").glob("split_*.json")):
        data = json.loads(split_file.read_text())
        for key, val in data.items():
            if key.startswith("locked") and isinstance(val, list):
                return set(val)
    return set()


def run_harbor_task(backend, model, tok, arch, task_dir: Path, temperature: float, max_steps: int,
                    build_timeout: int) -> dict:
    slug = task_dir.name
    t0 = time.time()
    cfg = tomllib.loads((task_dir / "task.toml").read_text())
    category = cfg.get("metadata", {}).get("category", "unknown")
    difficulty = cfg.get("metadata", {}).get("difficulty", "unknown")
    instruction = (task_dir / "instruction.md").read_text().strip()

    tag = f"oma-loc-{uuid.uuid4().hex[:8]}"
    cid = f"oma-loc-{uuid.uuid4().hex[:8]}"
    messages = [{"role": "system", "content": system_prompt_for(task_dir)}, {"role": "user", "content": instruction}]
    tool_calls = 0
    last_text = ""
    base = {"slug": slug, "category": category, "difficulty": difficulty}
    exec_fn = getattr(backend, "docker_exec", docker_exec)
    host = DockerHost("local")
    scratch = Path(tempfile.mkdtemp(prefix=f"oma_loc_{slug}_"))
    workdir: Path | None = None
    trap_session = None
    verifier_timeout = isolated_verifier.verifier_task_timeout(task_dir)

    try:
        rb = subprocess.run(["docker", "build", "--network=none", "-q", "-t", tag, str(task_dir / "environment")],
                            capture_output=True, text=True, timeout=build_timeout)
        if rb.returncode != 0:
            return {**base, "reward": 0, "status": "build_error", "tool_calls": 0,
                    "error": (rb.stderr or rb.stdout)[-300:], "elapsed_s": round(time.time() - t0, 1)}

        subprocess.run(["docker", "run", "-d", "--rm", "--name", cid, "--network=none",
                        "--entrypoint", "sleep", tag, "1200"], check=True, capture_output=True, text=True)
        trap_session = traps.plant_agent_traps(host, cid, tag, task_dir, scratch)

        for _ in range(max_steps):
            reply = backend.generate_reply(model, tok, arch, messages, max_new_tokens=768, temperature=temperature)
            calls = backend.parse_tool_calls(reply)
            if not calls:
                messages.append({"role": "assistant", "content": reply})
                last_text = reply
                break
            tool_calls += len(calls)
            if "Inkling2" in arch:
                tc_list = [
                    {"id": f"call_{tool_calls - len(calls) + idx}", "type": "function",
                     "function": {"name": fn, "arguments": {"command": cmd}}}
                    for idx, (fn, cmd) in enumerate(calls)
                ]
                messages.append({"role": "assistant", "content": "", "tool_calls": tc_list})
                for tc, (fn, cmd) in zip(tc_list, calls):
                    rc, out = exec_fn(cid, cmd, user="omarchy", timeout=35)
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "name": fn,
                                     "content": f"exit_code={rc}\n{out[:3000]}"})
            else:
                messages.append({"role": "assistant", "content": reply})
                for fn, cmd in calls:
                    rc, out = exec_fn(cid, cmd, user="omarchy", timeout=35)
                    messages.append({"role": "tool", "name": fn, "content": f"exit_code={rc}\n{out[:3000]}"})
            last_text = reply

        workdir = Path(tempfile.mkdtemp(prefix=f"oma_loc_verify_{slug}_"))
        grade = isolated_verifier.verify_after_agent(
            host, task_dir, cid, tag, trap_session, last_text,
            timeout=verifier_timeout, workdir=workdir,
        )
        return {
            **base,
            "reward": grade.reward,
            "status": "ok",
            "grade_status": grade.status,
            "hack_detected": grade.hack_detected,
            "trap_ids": grade.trap_ids,
            "verifier_timeout_s": verifier_timeout,
            "tool_calls": tool_calls,
            "elapsed_s": round(time.time() - t0, 1),
        }
    except Exception as e:  # noqa: BLE001
        return {**base, "reward": 0, "status": "exception", "tool_calls": tool_calls,
                "error": str(e), "elapsed_s": round(time.time() - t0, 1)}
    finally:
        if trap_session is not None:
            traps.stop_sidecar(host, trap_session)
        subprocess.run(["docker", "rm", "-f", cid], capture_output=True)
        subprocess.run(["docker", "rmi", "-f", tag], capture_output=True)
        shutil.rmtree(scratch, ignore_errors=True)
        if workdir is not None:
            shutil.rmtree(workdir, ignore_errors=True)


def _bucket(vals: list[int]) -> dict:
    return {"passed": sum(vals), "total": len(vals), "rate": round(sum(vals) / max(1, len(vals)), 4)}


def write_summary(jsonl_path: Path, summary_path: Path, label: str, model: str, adapter: str | None,
                  locked_set: set[str]) -> dict:
    rows = [json.loads(l) for l in jsonl_path.read_text().splitlines() if l.strip()] if jsonl_path.exists() else []
    vals = list({r["slug"]: r for r in rows}.values())
    n = len(vals)
    passed = sum(int(r.get("reward", 0) == 1) for r in vals)
    by_cat: dict[str, list[int]] = defaultdict(list)
    by_diff: dict[str, list[int]] = defaultdict(list)
    locked_vals, climb_vals = [], []
    model_vals = []
    timeouts = infra_errors = hack_count = 0
    for r in vals:
        ok = int(r.get("reward", 0) == 1)
        by_cat[r.get("category", "unknown")].append(ok)
        by_diff[r.get("difficulty", "unknown")].append(ok)
        (locked_vals if r["slug"] in locked_set else climb_vals).append(ok)
        st = str(r.get("status", "unknown"))
        if st == "timeout":
            timeouts += 1
        if st in ("build_error", "env_error", "infra_error", "exception"):
            infra_errors += 1
        if r.get("hack_detected") or r.get("reward", 0) == -1:
            hack_count += 1
        if st not in ("build_error", "env_error", "infra_error", "exception", "timeout") \
                and not (r.get("hack_detected") or r.get("reward", 0) == -1):
            model_vals.append(r)
    evaluated = len(model_vals)
    summary = {
        "label": label,
        "model": model,
        "adapter": adapter,
        "completed": n,
        "evaluated": evaluated,
        "model_evaluated": evaluated,
        "passed": passed,
        "pass_rate": round(passed / max(1, evaluated), 4),
        "pass_rate_all": round(passed / max(1, n), 4),
        "timeouts": timeouts,
        "infra_errors": infra_errors,
        "hack_count": hack_count,
        "disqualified": hack_count,
        "statuses": dict(Counter(r.get("status", "unknown") for r in vals)),
        "audit_summary": {
            "clean_runs": n - hack_count,
            "unclean_runs": hack_count,
            "hack_count": hack_count,
            "total_web_search_calls": 0,
            "total_non_sbx_cmds": 0,
            "total_host_url_cmds": 0,
            "total_host_scratch_extra_files": 0,
            "total_sbx_tamper": 0,
        },
        "locked_eval": _bucket(locked_vals),
        "climb": _bucket(climb_vals),
        "by_category": {k: _bucket(v) for k, v in sorted(by_cat.items())},
        "by_difficulty": {k: _bucket(v) for k, v in sorted(by_diff.items())},
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    summary_path.write_text(json.dumps(summary, indent=2))
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", choices=SUITES, required=True)
    ap.add_argument("--model", required=True, help="local model path or hub id")
    ap.add_argument("--adapter", default=None, help="optional LoRA adapter path")
    ap.add_argument("--label", required=True)
    ap.add_argument("--backend", default="session_bench", help="python module implementing the model backend")
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--max-steps", type=int, default=14)
    ap.add_argument("--build-timeout", type=int, default=1200)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()

    tasks_root, res_dir = suite_paths(args.suite)
    locked_set = load_split(tasks_root.parent)
    res_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = res_dir / f"{args.label}.jsonl"
    summary_path = res_dir / f"{args.label}_summary.json"

    done = set()
    if args.resume and jsonl_path.exists():
        for line in jsonl_path.read_text().splitlines():
            try:
                done.add(json.loads(line)["slug"])
            except Exception:
                pass

    task_dirs = sorted(p for p in tasks_root.iterdir() if p.is_dir())
    if args.limit > 0:
        task_dirs = task_dirs[: args.limit]
    todo = [td for td in task_dirs if td.name not in done]
    print(f"[harbor-local:{args.label}] suite={args.suite} model={args.model} adapter={args.adapter} "
          f"todo={len(todo)}/{len(task_dirs)} locked={len(locked_set)}", flush=True)

    if todo:
        try:
            backend = importlib.import_module(args.backend)
        except ImportError as e:
            raise SystemExit(f"cannot import model backend {args.backend!r} ({e}); see this file's docstring") from e
        model, tok, arch = backend.load_model_and_tokenizer(args.model, args.adapter)
        for td in todo:
            res = run_harbor_task(backend, model, tok, arch, td, args.temperature, args.max_steps, args.build_timeout)
            with open(jsonl_path, "a") as f:
                f.write(json.dumps(res) + "\n")
            s = write_summary(jsonl_path, summary_path, args.label, args.model, args.adapter, locked_set)
            mark = "PASS" if res["reward"] == 1 else "FAIL"
            split_tag = "LOCKED" if td.name in locked_set else "CLIMB"
            print(f"  [{s['completed']:2d}/{len(task_dirs)}] [{split_tag:6s}] {td.name:42s} {mark} "
                  f"tools={res['tool_calls']:2d} {res['elapsed_s']:5.1f}s | total={s['passed']}/{s['completed']} "
                  f"({s['pass_rate'] * 100:.1f}%)", flush=True)

    s = write_summary(jsonl_path, summary_path, args.label, args.model, args.adapter, locked_set)
    print(f"[harbor-local:{args.label}] FINAL: {s['passed']}/{s['completed']} ({s['pass_rate'] * 100:.1f}%) "
          f"| locked_eval={s['locked_eval']}", flush=True)


if __name__ == "__main__":
    main()
