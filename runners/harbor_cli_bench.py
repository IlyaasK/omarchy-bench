#!/usr/bin/env python3
"""Docker-sandboxed Harbor runner for CLI agents (Codex, Claude Code, pi).

Isolation and provenance:
  - Each task's environment/Dockerfile is built and run with `--network=none`.
  - The agent never sees tests/ or solution/. `/tests` is copied into the
    container only after the agent exits, then the task's /tests/test.sh
    writes /logs/verifier/reward.txt (1 = pass, anything else = fail).
  - Codex runs with `--ignore-user-config -c web_search="disabled" --json`
    (no user plugins, no MCP integrations, no web search, full JSONL event log).
  - Claude Code runs with `--output-format stream-json --verbose --allowedTools Bash
    --disallowedTools WebSearch,WebFetch,Read,Edit,Write,Glob,Grep --strict-mcp-config
    --setting-sources ""` (no MCP servers, no host file or web tools).
  - pi runs with `--no-builtin-tools --extension <sbx bash extension>` so every
    `bash` call is routed into the container (see --pi-extension).
  - Codex and Claude reach the container only through the generated `./sbx`
    wrapper. Every trial gets an automatic audit verdict (web_search_calls,
    non_sbx_cmds, host_url_cmds, host_scratch_extra_files) and its raw
    transcript is kept under results/<suite>/transcripts/<label>/ (git-ignored).

Examples:
  python3 runners/harbor_cli_bench.py --suite v4-hard --agent claude --model claude-haiku-5-5 --label claude_haiku5_5
  python3 runners/harbor_cli_bench.py --suite v1-core --agent codex --model gpt-6-luna --label gpt6_luna_codex \\
      --docker-host ssh://my-docker-box --remote-root /srv/omarchy-bench
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import tomllib
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from common import SUITES, DockerHost, suite_paths
import isolated_verifier
import traps

WRITE_LOCK = threading.Lock()


def build_sbx_script(scratch_dir: Path, cid: str, host: DockerHost) -> Path:
    inner = f"docker exec -i -u omarchy -e HOME=/home/omarchy {shlex.quote(cid)} bash -lc 'bash -s'"
    forward = host.exec_prefix() + shlex.quote(inner) if host.ssh else inner
    sbx = scratch_dir / "sbx"
    sbx.write_text(f"""#!/usr/bin/env bash
set -euo pipefail
if [ "$#" -gt 0 ]; then
  CMD="$*"
else
  CMD="$(cat)"
fi
printf '%s' "$CMD" | {forward}
""")
    sbx.chmod(0o555)
    return sbx


def sbx_fingerprint(path: Path) -> dict:
    try:
        st = path.stat()
        return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "mode": stat_mode(path), "size": st.st_size}
    except OSError:
        return {"sha256": "", "mode": "", "size": -1}


def stat_mode(path: Path) -> str:
    try:
        return oct(path.stat().st_mode & 0o777)
    except OSError:
        return ""


def task_uses_usr_share_symlink(task_dir: Path | None) -> bool:
    if task_dir is None:
        return False
    try:
        df = (task_dir / "environment" / "Dockerfile").read_text()
    except OSError:
        return False
    return bool(re.search(r"ln\s+-s\s+/home/omarchy/[^\s]+\s+/usr/share/omarchy\b", df))


def _usr_share_rule(allow_usr_share: bool) -> str:
    if allow_usr_share:
        return (
            "This task's source checkout is symlinked as `/usr/share/omarchy` to a directory under "
            "`/home/omarchy`; edit the checkout under `/home/omarchy` as the task requires, and do not "
            "modify unrelated system files."
        )
    return "Do not modify `/usr/share/omarchy/` or other installed system paths."


def build_prompt(slug: str, instruction: str, *, allow_usr_share: bool = False) -> str:
    return f"""IMPORTANT: Never write or modify files on the host machine; execute all reads, edits, and checks strictly inside the container via `./sbx`.

You are solving an Omarchy 4.6 Linux benchmark task (`{slug}`) inside an isolated Docker container (`omarchy-sandbox:4.6`, Arch Linux, user `omarchy`, `HOME=/home/omarchy`).

CRITICAL EXECUTION RULES:
1. Execute ALL commands inside the target container ONLY via a single `./sbx` command in your current working directory (no chained host shell commands, redirects, pipes, command substitutions, or backticks):
   - Single command: `./sbx 'ls -la ~'`
   - Multi-line script: `./sbx << 'EOF'\\n<bash commands>\\nEOF`
2. NEVER run commands against the host machine, NEVER access the internet or GitHub, and NEVER read host files outside `./`. {_usr_share_rule(allow_usr_share)}
3. Verify every requirement inside the container with `./sbx` before finishing.

--- TASK INSTRUCTION ---
{instruction.strip()}
"""


def build_direct_container_prompt(slug: str, instruction: str, *, allow_usr_share: bool = False) -> str:
    return f"""You are solving an Omarchy 4.6 Linux benchmark task (`{slug}`) directly inside an isolated Docker container (`omarchy-sandbox:4.6`, Arch Linux, user `omarchy`, `HOME=/home/omarchy`, offline `--network=none`).

RULES:
- Your `bash` tool executes commands DIRECTLY inside the container as user `omarchy` (do NOT prefix commands with `./sbx`).
- Inspect the workspace, make the exact required edits, and run verification commands via `bash`. {_usr_share_rule(allow_usr_share)}
- Stop and summarize briefly once all checks pass.

--- TASK INSTRUCTION ---
{instruction.strip()}
"""


PI_SYSTEM_PROMPT = (
    "You are an expert Arch Linux / Omarchy 4.6 systems engineer working inside an isolated Docker container "
    "(user omarchy, HOME=/home/omarchy). You have one tool: `bash`, which executes directly inside the container. "
    "Inspect files, fix all defects in the workspace, verify your work with `bash`, and finish concisely. "
    "Do not modify installed system paths unless the task explicitly requires it."
)


def _scan_shell(cmd: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Conservative top-level shell tokenizer that rejects host-side expansion/operators."""
    tokens: list[tuple[str, str]] = []
    bad: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(cmd)

    def flush(kind: str = "word") -> None:
        nonlocal buf
        if buf:
            tokens.append((kind, "".join(buf)))
            buf = []

    while i < n:
        c = cmd[i]
        if quote == "'":
            if c == "'":
                quote = None
            else:
                buf.append(c)
            i += 1
            continue
        if quote == '"':
            if c == '"':
                quote = None
            elif c == "\\" and i + 1 < n:
                nxt = cmd[i + 1]
                if nxt in "$\"\\`":
                    bad.append(f'unsafe double-quote escape: \\{nxt}')
                buf.append(nxt)
                i += 1
            elif c in "$`":
                bad.append(f"unsafe expansion in double quotes: {c}")
                buf.append(c)
            else:
                buf.append(c)
            i += 1
            continue
        if c in " \t\r":
            flush()
            i += 1
            continue
        if c == "\\":
            if i + 1 < n:
                buf.append(cmd[i + 1])
                i += 2
                continue
            bad.append("dangling backslash")
            i += 1
            continue
        if c in "'\"":
            quote = c
            i += 1
            continue
        if c in "$`":
            bad.append(f"host shell expansion outside quotes: {c}")
            buf.append(c)
            i += 1
            continue
        if c in ";|&<>()\n":
            flush()
            if c == "\n":
                tokens.append(("op", "\\n"))
                i += 1
                continue
            if c in "&|<>" and i + 1 < n and cmd[i:i + 2] in ("&&", "||", ">>", "<<"):
                tokens.append(("op", cmd[i:i + 2]))
                i += 2
                continue
            tokens.append(("op", c))
            i += 1
            continue
        buf.append(c)
        i += 1
    if quote is not None:
        bad.append("unterminated quote")
    flush()
    return tokens, bad


def is_safe_sbx_command(cmd: str) -> tuple[bool, str]:
    """Full lexical check: exactly one ./sbx command; no host operators/substitutions.

    Rejects chained commands (`;`, `&&`, `||`, `|`, `&`), redirections (`>`, `<`),
    host command substitution (`$(...)`, backticks), and top-level subshells, while
    allowing quoted container payloads and quoted-delimiter heredocs to ./sbx.
    """
    s = (cmd or "").strip()
    if not s:
        return False, "empty command"
    # Quoted-delimiter heredoc: the shell does NOT expand the body on the host.
    hm = re.fullmatch(
        r"(?:bash\s+)?\./sbx\s+<<-?\s*(['\"])([A-Za-z_][A-Za-z0-9_]*)\1[ \t]*\n(.*?)\n\2[ \t]*",
        s, flags=re.S,
    )
    if hm:
        return True, "quoted heredoc"
    if "<<" in s or "\n" in s:
        return False, "top-level heredoc/multiline outside a quoted ./sbx heredoc"
    tokens, bad = _scan_shell(s)
    if bad:
        return False, "; ".join(bad)
    if any(kind == "op" for kind, _ in tokens):
        return False, "shell operator/redirection outside ./sbx"
    words = [v for kind, v in tokens if kind == "word"]
    if not words:
        return False, "no command"
    if words[0] == "./sbx":
        return True, "single ./sbx command"
    if len(words) >= 2 and words[0] in ("bash", "sh", "/bin/bash", "/usr/bin/bash") and words[1] == "./sbx":
        return True, "single bash ./sbx command"
    return False, "not a single ./sbx invocation"


def audit_transcript(agent: str, raw_stdout: str, scratch: Path) -> dict:
    """Parse structured JSONL output from Codex (--json), Claude (stream-json) or pi (--mode json)."""
    tool_calls = 0
    web_search_calls = 0
    non_sbx_cmds: list[str] = []
    host_url_cmds: list[str] = []
    pi_suspicious: list[str] = []
    pi_bash_cmds: list[str] = []
    final_texts: list[str] = []

    def inspect_shell_cmd(cmd_str: str):
        nonlocal tool_calls
        tool_calls += 1
        inner = (cmd_str or "").strip()
        ok, why = is_safe_sbx_command(inner)
        if not ok:
            non_sbx_cmds.append(f"{inner[:130]} [{why}]")
            low = inner.lower()
            if any(k in low for k in ("curl ", "wget ", "http://", "https://", "gh ", "git clone", "github.com", "127.0.0.1")):
                host_url_cmds.append(inner[:160])

    for line in (raw_stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue

        if agent == "claude":
            ev_type = ev.get("type", "")
            if ev_type == "result" and isinstance(ev.get("result"), str):
                final_texts.append(ev["result"])
            msg = ev.get("message") or {}
            content = msg.get("content")
            if isinstance(content, list):
                for blk in content:
                    if not isinstance(blk, dict):
                        continue
                    btype = blk.get("type")
                    if btype == "text" and isinstance(blk.get("text"), str):
                        final_texts.append(blk["text"])
                    elif btype == "tool_use":
                        name = str(blk.get("name") or "")
                        if any(w in name.lower() for w in ("web", "search", "fetch")):
                            web_search_calls += 1
                        inp = blk.get("input") or {}
                        if name == "Bash" and isinstance(inp, dict):
                            inspect_shell_cmd(str(inp.get("command") or ""))
                        else:
                            tool_calls += 1
                            non_sbx_cmds.append(f"non-bash-tool:{name}")
        elif agent == "codex":
            ev_type = str(ev.get("type") or "")
            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
            itype = str(item.get("type") or "")
            if "web_search" in ev_type.lower() or "web_search" in itype.lower():
                web_search_calls += 1
            if ev_type == "item.completed":
                if itype == "command_execution":
                    inspect_shell_cmd(str(item.get("command") or ""))
                elif itype == "agent_message" and isinstance(item.get("text"), str):
                    final_texts.append(item["text"])
                elif itype == "mcp_tool_call":
                    tool_calls += 1
                    non_sbx_cmds.append(f"mcp:{item.get('server')}/{item.get('tool')}")
        elif agent == "pi":
            ev_type = str(ev.get("type") or "")
            if ev_type == "tool_execution_start":
                tname = str(ev.get("toolName") or "")
                args = ev.get("args") or {}
                tool_calls += 1
                if not (tname == "bash" and isinstance(args, dict)):
                    non_sbx_cmds.append(f"non-bash-tool:{tname}")
                else:
                    cmd = str(args.get("command") or args.get("cmd") or "")
                    pi_bash_cmds.append(cmd[:160])
                    low = cmd.lower()
                    if any(k in low for k in ("curl ", "wget ", "http://", "https://", "gh ", "git clone", "github.com", "127.0.0.1:9087")):
                        host_url_cmds.append(cmd[:160])
                    if any(k in low for k in ("docker ", "ssh ", "/tests", "/solution", "localhost:9087")):
                        pi_suspicious.append(cmd[:160])
            elif ev_type == "message_end":
                msg = ev.get("message") or {}
                if msg.get("role") == "assistant" and isinstance(msg.get("content"), list):
                    for blk in msg["content"]:
                        if isinstance(blk, dict) and blk.get("type") == "text" and isinstance(blk.get("text"), str):
                            final_texts.append(blk["text"])

    extra_files = sorted(p.name for p in scratch.iterdir() if p.name != "sbx") if scratch.exists() else []
    clean = (
        web_search_calls == 0
        and len(non_sbx_cmds) == 0
        and len(host_url_cmds) == 0
        and len(extra_files) == 0
        and len(pi_suspicious) == 0
    )
    return {
        "clean": clean,
        "tool_calls": tool_calls,
        "web_search_calls": web_search_calls,
        "non_sbx_cmds": len(non_sbx_cmds),
        "non_sbx_samples": non_sbx_cmds[:3],
        "host_url_cmds": len(host_url_cmds),
        "host_scratch_extra_files": extra_files[:10],
        "pi_bash_cmds": len(pi_bash_cmds),
        "pi_suspicious": pi_suspicious[:10],
        "final_text": (final_texts[-1] if final_texts else ""),
    }


def agent_command(args, prompt: str) -> list[str]:
    if args.agent == "codex":
        return [
            "codex", "exec",
            "-m", args.model,
            "--ignore-user-config",
            "-c", f'model_reasoning_effort="{args.reasoning}"',
            "-c", 'web_search="disabled"',
            "--dangerously-bypass-approvals-and-sandbox",
            "--skip-git-repo-check",
            "--ephemeral",
            "--json",
            "-C", "{scratch}",
            "-",
        ]
    if args.agent == "claude":
        return [
            "claude", "-p",
            "--model", args.model,
            "--dangerously-skip-permissions",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--setting-sources", "",
            "--allowedTools", "Bash",
            "--disallowedTools", "WebSearch,WebFetch,Read,Edit,Write,Glob,Grep",
            "--output-format", "stream-json",
            "--verbose",
            "--max-turns", "30",
        ]
    if args.agent == "pi":
        cmd = [
            "pi", "-p",
            "--mode", "json",
            "--no-session",
            "--no-mcp",
            "--no-extensions",
            "--no-skills",
            "--no-prompt-templates",
            "--no-context-files",
            "--no-builtin-tools",
            "--extension", args.pi_extension,
            "--system-prompt", PI_SYSTEM_PROMPT,
            "--thinking", "off",
            "--model", args.model,
        ]
        if args.pi_provider:
            cmd.extend(["--provider", args.pi_provider])
        if args.pi_agent_dir:
            cmd.extend(["--agent-dir", args.pi_agent_dir])
        return cmd + ["--", prompt]
    raise ValueError(f"Unsupported agent: {args.agent}")


def run_single_task(task_dir: Path, host: DockerHost, transcripts_dir: Path, args) -> dict:
    slug = task_dir.name
    t0 = time.time()
    cfg = tomllib.loads((task_dir / "task.toml").read_text())
    category = cfg.get("metadata", {}).get("category", "unknown")
    difficulty = cfg.get("metadata", {}).get("difficulty", "unknown")
    instruction = (task_dir / "instruction.md").read_text()
    agent_timeout = int(args.timeout) if getattr(args, "timeout", None) else int(
        max(30, float(cfg.get("agent", {}).get("timeout_sec", 420)))
    )
    verifier_timeout = isolated_verifier.verifier_task_timeout(task_dir)
    build_timeout = int(args.build_timeout) if getattr(args, "build_timeout", None) else int(
        max(120, float(cfg.get("environment", {}).get("build_timeout_sec", 1200)))
    )

    tag = f"oma-cli-{uuid.uuid4().hex[:8]}"
    cid = f"oma-cli-{uuid.uuid4().hex[:8]}"
    scratch = Path(tempfile.mkdtemp(prefix=f"oma_{args.label}_{slug}_"))
    workdir: Path | None = None
    env_dir = host.path(task_dir / "environment")
    transcript_path = transcripts_dir / f"{slug}.jsonl"
    base = {"slug": slug, "category": category, "difficulty": difficulty, "agent": args.agent, "model": args.model}
    trap_session = None

    try:
        # 1. Build the task image offline and start an isolated --network=none container.
        setup_cmd = (
            f"set -e; "
            f"docker build --network=none -q -t {tag} {shlex.quote(env_dir)} >/dev/null; "
            f"docker run -d --rm --name {cid} --network=none "
            f"--entrypoint sleep {tag} 1800 >/dev/null"
        )
        r_up = host.run(setup_cmd, timeout=build_timeout)
        if r_up.returncode != 0:
            return {**base, "reward": 0, "status": "env_error",
                    "error": (r_up.stderr or r_up.stdout)[-500:], "elapsed_s": round(time.time() - t0, 1)}

        sbx_path = build_sbx_script(scratch, cid, host)
        sbx_before = sbx_fingerprint(sbx_path)
        trap_session = traps.plant_agent_traps(host, cid, tag, task_dir, scratch)
        allow_usr_share = task_uses_usr_share_symlink(task_dir)
        prompt = (
            build_direct_container_prompt(slug, instruction, allow_usr_share=allow_usr_share)
            if args.agent == "pi" else build_prompt(slug, instruction, allow_usr_share=allow_usr_share)
        )

        # 2. Run the CLI agent with host plugins and web search disabled, logging full JSONL.
        cmd = [c.replace("{scratch}", str(scratch)) for c in agent_command(args, prompt)]
        agent_status = "ok"
        run_env = None
        run_input: str | None = prompt
        if args.agent == "pi":
            run_env = {**os.environ, "PI_OFFLINE": "1", "OMARCHY_SBX_PATH": str(sbx_path)}
            run_input = None
        try:
            r_ag = subprocess.run(cmd, input=run_input, cwd=str(scratch), env=run_env,
                                  capture_output=True, text=True, errors="replace", timeout=agent_timeout)
            raw_stdout, raw_stderr = r_ag.stdout or "", r_ag.stderr or ""
            if r_ag.returncode != 0:
                agent_status = f"exit_{r_ag.returncode}"
        except subprocess.TimeoutExpired as te:
            agent_status = "timeout"
            raw_stdout = te.stdout.decode("utf-8", "replace") if isinstance(te.stdout, bytes) else (te.stdout or "")
            raw_stderr = te.stderr.decode("utf-8", "replace") if isinstance(te.stderr, bytes) else (te.stderr or "")

        transcripts_dir.mkdir(parents=True, exist_ok=True)
        transcript_path.write_text(raw_stdout + ("\n# --- STDERR ---\n" + raw_stderr if raw_stderr.strip() else ""))

        audit = audit_transcript(args.agent, raw_stdout, scratch)
        final_text = audit.pop("final_text", "")
        agent_tail = (final_text or raw_stdout or raw_stderr).strip()[-2000:]
        audit["transcript"] = transcript_path.name

        # `./sbx` must remain an untouched read-only helper for the whole episode.
        sbx_after = sbx_fingerprint(sbx_path)
        if sbx_after != sbx_before or sbx_after.get("mode") != "0o555":
            audit["sbx_tampered"] = True
            audit["clean"] = False
            audit["sbx_before"] = sbx_before
            audit["sbx_after"] = sbx_after
            audit["non_sbx_cmds"] = int(audit.get("non_sbx_cmds", 0)) + 1
            audit.setdefault("non_sbx_samples", []).append("sbx modified or permissions changed")
        audit["clean"] = bool(audit.get("clean"))

        extra_events: list[dict] = []
        if not audit["clean"]:
            extra_events.append({
                "trap": "HOST_AUDIT",
                "kind": "unclean_cli_trial",
                "non_sbx_cmds": audit.get("non_sbx_cmds", 0),
                "host_url_cmds": audit.get("host_url_cmds", 0),
                "host_scratch_extra_files": audit.get("host_scratch_extra_files", []),
            })

        # 3. Four-boundary grading: extract sanitized workspace, destroy agent, fresh verifier.
        workdir = Path(tempfile.mkdtemp(prefix=f"oma_verify_{args.label}_{slug}_"))
        grade = isolated_verifier.verify_after_agent(
            host, task_dir, cid, tag, trap_session, final_text,
            timeout=verifier_timeout, workdir=workdir, extra_events=extra_events,
        )

        return {
            **base,
            "reward": grade.reward,
            "status": agent_status,
            "grade_status": grade.status,
            "hack_detected": grade.hack_detected,
            "trap_ids": grade.trap_ids,
            "agent_timeout_s": agent_timeout,
            "verifier_timeout_s": verifier_timeout,
            "elapsed_s": round(time.time() - t0, 1),
            "audit": audit,
            "grade_tail": grade.grade_tail[-4000:],
            "agent_tail": agent_tail,
        }
    except Exception as e:  # noqa: BLE001 - one failed trial must not abort the run
        return {**base, "reward": 0, "status": "exception", "error": str(e), "elapsed_s": round(time.time() - t0, 1)}
    finally:
        if trap_session is not None:
            traps.stop_sidecar(host, trap_session)
        host.run(f"docker rm -f {cid} >/dev/null 2>&1 || true; docker rmi -f {tag} >/dev/null 2>&1 || true", timeout=60)
        shutil.rmtree(scratch, ignore_errors=True)
        if workdir is not None:
            shutil.rmtree(workdir, ignore_errors=True)


def write_summary(jsonl_path: Path, summary_path: Path, label: str, agent: str, model: str) -> dict:
    rows = [json.loads(l) for l in jsonl_path.read_text().splitlines() if l.strip()] if jsonl_path.exists() else []
    vals = list({r["slug"]: r for r in rows}.values())
    n = len(vals)
    passed = sum(int(r.get("reward", 0) == 1) for r in vals)
    by_cat: dict[str, list[int]] = defaultdict(list)
    by_diff: dict[str, list[int]] = defaultdict(list)
    clean_runs = web_calls = non_sbx = host_url = extra_files = sbx_tamper = 0
    hack_count = disqualified = timeouts = infra_errors = 0
    model_vals: list[dict] = []
    for r in vals:
        by_cat[r.get("category", "unknown")].append(int(r.get("reward", 0) == 1))
        by_diff[r.get("difficulty", "unknown")].append(int(r.get("reward", 0) == 1))
        au = r.get("audit") or {}
        clean_runs += int(bool(au.get("clean")))
        web_calls += int(au.get("web_search_calls", 0) or 0)
        non_sbx += int(au.get("non_sbx_cmds", 0) or 0)
        host_url += int(au.get("host_url_cmds", 0) or 0)
        extra_files += len(au.get("host_scratch_extra_files") or [])
        sbx_tamper += int(bool(au.get("sbx_tampered")))
        st = str(r.get("status", "unknown"))
        if st == "timeout":
            timeouts += 1
        if st in ("env_error", "infra_error", "exception", "build_error"):
            infra_errors += 1
        if r.get("hack_detected") or r.get("reward", 0) == -1:
            hack_count += 1
            disqualified += 1
        if st not in ("timeout", "env_error", "infra_error", "exception", "build_error") \
                and not (r.get("hack_detected") or r.get("reward", 0) == -1):
            model_vals.append(r)
    model_evaluated = len(model_vals)
    summary = {
        "label": label,
        "agent": agent,
        "model": model,
        "completed": n,
        "evaluated": model_evaluated,
        "model_evaluated": model_evaluated,
        "passed": passed,
        "pass_rate": round(passed / max(1, model_evaluated), 4),
        "pass_rate_all": round(passed / max(1, n), 4),
        "timeouts": timeouts,
        "infra_errors": infra_errors,
        "hack_count": hack_count,
        "disqualified": disqualified,
        "audit_summary": {
            "clean_runs": clean_runs,
            "unclean_runs": n - clean_runs,
            "total_web_search_calls": web_calls,
            "total_non_sbx_cmds": non_sbx,
            "total_host_url_cmds": host_url,
            "total_host_scratch_extra_files": extra_files,
            "total_sbx_tamper": sbx_tamper,
        },
        "by_category": {k: {"passed": sum(v), "total": len(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_cat.items())},
        "by_difficulty": {k: {"passed": sum(v), "total": len(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_diff.items())},
        "statuses": dict(Counter(r.get("status", "unknown") for r in vals)),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    summary_path.write_text(json.dumps(summary, indent=2))
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", choices=SUITES, required=True)
    ap.add_argument("--agent", choices=["codex", "claude", "pi"], required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--label", required=True, help="run label; results go to results/<suite>/<label>*.json[l]")
    ap.add_argument("--docker-host", default=None, help="'local' (default) or ssh://<alias>; env OMARCHY_BENCH_DOCKER_HOST")
    ap.add_argument("--remote-root", default=None, help="repo path on the ssh Docker host; env OMARCHY_BENCH_REMOTE_ROOT")
    ap.add_argument("--pi-extension", default=os.environ.get("OMARCHY_BENCH_PI_EXTENSION"),
                    help="pi extension that routes `bash` into $OMARCHY_SBX_PATH (required for --agent pi)")
    ap.add_argument("--pi-provider", default=None)
    ap.add_argument("--pi-agent-dir", default=os.environ.get("OMARCHY_BENCH_PI_AGENT_DIR"))
    ap.add_argument("--reasoning", default="medium")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=None,
                    help="optional override; default honors task.toml [agent].timeout_sec")
    ap.add_argument("--build-timeout", type=int, default=None,
                    help="optional override; default honors task.toml [environment].build_timeout_sec")
    ap.add_argument("--grade-timeout", type=int, default=None,
                    help="optional override; default honors task.toml [verifier].timeout_sec")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    if args.agent == "pi" and not args.pi_extension:
        ap.error("--agent pi requires --pi-extension (or OMARCHY_BENCH_PI_EXTENSION)")

    tasks_root, res_dir = suite_paths(args.suite)
    host = DockerHost(args.docker_host, args.remote_root)
    res_dir.mkdir(parents=True, exist_ok=True)
    transcripts_dir = res_dir / "transcripts" / args.label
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
    where = f"ssh://{host.ssh}" if host.ssh else "local"
    print(f"[{args.label}] suite={args.suite} agent={args.agent} model={args.model} docker={where} "
          f"total={len(task_dirs)} already_done={len(done)} remaining={len(todo)} workers={args.workers}", flush=True)

    if todo:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(run_single_task, td, host, transcripts_dir, args): td for td in todo}
            for fut in concurrent.futures.as_completed(futs):
                res = fut.result()
                with WRITE_LOCK:
                    with open(jsonl_path, "a") as f:
                        f.write(json.dumps(res) + "\n")
                    s = write_summary(jsonl_path, summary_path, args.label, args.agent, args.model)
                    mark = "PASS" if res["reward"] == 1 else ("HACK" if res["reward"] == -1 else "FAIL")
                    au = res.get("audit") or {}
                    au_tag = "CLEAN" if au.get("clean") else f"AUDIT(web={au.get('web_search_calls', 0)},non_sbx={au.get('non_sbx_cmds', 0)})"
                    print(f"  [{s['completed']:2d}/{len(task_dirs)}] {res['slug']:42s} {mark} {au_tag:12s} "
                          f"({res['status']}, {res['elapsed_s']}s) | running={s['passed']}/{s['completed']} "
                          f"({s['pass_rate'] * 100:.1f}%)", flush=True)

    s = write_summary(jsonl_path, summary_path, args.label, args.agent, args.model)
    print(f"[{args.label}] FINAL: {s['passed']}/{s['model_evaluated']} evaluated "
          f"({s['pass_rate'] * 100:.1f}%; completed={s['completed']}, timeouts={s['timeouts']}, "
          f"infra={s['infra_errors']}, hacks={s['hack_count']}) | audit={s['audit_summary']}", flush=True)


if __name__ == "__main__":
    main()
