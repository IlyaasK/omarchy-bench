"""Shared helpers for the omarchy-bench runners.

Path layout (relative to the repository root):
    suites/<suite>/tasks/<task-id>/      Harbor tasks
    suites/<suite>/manifests/            provenance and split manifests
    results/<suite>/<label>.jsonl        per-trial rows (git-ignored)
    results/<suite>/<label>_summary.json compact summary (committed)
    results/<suite>/transcripts/<label>/ raw agent transcripts (git-ignored)

Docker host:
    Containers run on the local Docker daemon by default. To use a remote
    Docker host, pass --docker-host ssh://<ssh-alias> (or set
    OMARCHY_BENCH_DOCKER_HOST) and --remote-root /path/to/omarchy-bench on that
    host (or set OMARCHY_BENCH_REMOTE_ROOT). The remote checkout must match the
    local one, including hydrated toolchains and checkouts.
"""
from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SUITES = ("v1-core", "v2-hard", "v3-real", "v4-hard")
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15"]


def suite_paths(suite: str, repo_root: Path = REPO_ROOT) -> tuple[Path, Path]:
    if suite not in SUITES:
        raise SystemExit(f"unknown suite {suite!r}; choose from {', '.join(SUITES)}")
    return repo_root / "suites" / suite / "tasks", repo_root / "results" / suite


class DockerHost:
    """Runs shell snippets either locally or on an ssh-reachable Docker host."""

    def __init__(self, spec: str | None = None, remote_root: str | None = None,
                 repo_root: Path = REPO_ROOT):
        spec = spec or os.environ.get("OMARCHY_BENCH_DOCKER_HOST", "local")
        self.ssh = spec[len("ssh://"):] if spec.startswith("ssh://") else None
        if spec not in ("local",) and not self.ssh:
            raise SystemExit(f"--docker-host must be 'local' or 'ssh://<alias>', got {spec!r}")
        self.repo_root = repo_root
        self.remote_root = remote_root or os.environ.get("OMARCHY_BENCH_REMOTE_ROOT")
        if self.ssh and not self.remote_root:
            raise SystemExit("--remote-root (or OMARCHY_BENCH_REMOTE_ROOT) is required with an ssh Docker host")

    def path(self, local_path: Path) -> str:
        """Translate a path inside the local repo to the path the Docker host sees."""
        local_path = Path(local_path).resolve()
        if not self.ssh:
            return str(local_path)
        rel = local_path.relative_to(self.repo_root)
        return f"{self.remote_root.rstrip('/')}/{rel.as_posix()}"

    def run(self, cmd: str, timeout: int = 120, input_text: str | None = None):
        argv = ["ssh", *SSH_OPTS, self.ssh, cmd] if self.ssh else ["bash", "-c", cmd]
        return subprocess.run(argv, input=input_text, capture_output=True, text=True,
                              errors="replace", timeout=timeout)

    def run_bytes(self, cmd: str, timeout: int = 120, input_bytes: bytes | None = None):
        """Run a shell snippet with binary-safe stdin/stdout (used for sanitized tar streams)."""
        argv = ["ssh", *SSH_OPTS, self.ssh, cmd] if self.ssh else ["bash", "-c", cmd]
        return subprocess.run(argv, input=input_bytes, capture_output=True, timeout=timeout)

    def exec_prefix(self) -> str:
        """Shell prefix that forwards a command string to the Docker host (for ./sbx)."""
        if not self.ssh:
            return ""
        return "ssh " + " ".join(SSH_OPTS) + " " + shlex.quote(self.ssh) + " "
