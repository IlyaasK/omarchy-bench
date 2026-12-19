#!/usr/bin/env python3
"""Four-boundary isolated verification for omarchy-bench.

1. Agent transcript audited separately.
2. Declared roots only cross agent -> verifier via streamed sanitized tar
   (tarfile.data_filter rejects traversal/devices/links/escapes; hard links,
   FIFOs, setuid/setgid and absolute symlinks are rejected up front).
3. Agent destroyed, then fresh verifier: --network=none, --cap-drop=ALL,
   --security-opt=no-new-privileges, plus only staging/runuser caps.
4. Reward 1 needs test.sh rc==0 AND root-owned reward.txt==1; traps force -1.
"""

from __future__ import annotations

import io
import os
import posixpath
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from common import SSH_OPTS, DockerHost
from traps import (
    TrapSession,
    collect_trap_events,
    hack_report,
    inspect_and_kill_leftovers,
    stop_sidecar,
    write_hack_json,
)

FORBIDDEN_PREFIXES = ("/logs/verifier", "/tests", "/solution", "/usr/share/omarchy")
MAX_ARTIFACT_BYTES = 1536 * 1024 * 1024
MAX_ARTIFACT_MEMBERS = 50_000
VERIFIER_ENV = {
    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
    "HOME": "/home/omarchy",
    "PYTHONSAFEPATH": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONNOUSERSITE": "1",
    "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
}
TASK_EXTRA_CAPS = {"oma-v3-06-real-nft-systemd-bwrap-policy": ("NET_ADMIN", "SYS_CHROOT")}
# Ephemeral runtime socket symlinks auto-created by libpulse when tools like pactl probe audio.
EPHEMERAL_EXPORT_EXCLUDES = ("home/omarchy/.config/pulse/*-runtime",)
_CHUNK = 64 * 1024
_EXTRACT_SCRIPT = (
    "set -e\n"
    "rm -rf /home/omarchy\n"
    "mkdir -p /home/omarchy\n"
    "/usr/bin/tar --no-same-owner -xpf - -C /\n"
    "chmod 0755 /home/omarchy\n"
    "chown -R omarchy:omarchy /home/omarchy"
)


class ArtifactRejected(ValueError):
    """Agent export violates the artifact boundary."""


@dataclass
class VerifyResult:
    reward: int
    status: str
    test_rc: int | None
    reward_txt: str
    hack_detected: bool
    trap_ids: list[str]
    hack: dict[str, Any]
    grade_tail: str

    def as_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        d["grade_status"] = d.pop("status")
        return d


def declared_export_paths(task_dir: Path) -> list[str]:
    """Return absolute workspace roots permitted to cross the artifact boundary."""
    import tomllib

    roots = ["/home/omarchy"]
    cfg_path = task_dir / "task.toml"
    artifacts = tomllib.loads(cfg_path.read_text()).get("artifacts") if cfg_path.is_file() else None
    if isinstance(artifacts, list):
        for item in artifacts:
            src = item.get("source") if isinstance(item, dict) else item
            if not isinstance(src, str) or not src.startswith("/"):
                continue
            norm = posixpath.normpath(src)
            if any(norm == p or norm.startswith(p + "/") for p in FORBIDDEN_PREFIXES):
                raise ArtifactRejected(f"declared forbidden artifact path: {src}")
            if norm not in roots:
                roots.append(norm)
    return roots


def _within_roots(name: str, roots: list[str]) -> bool:
    return any(name == r or name.startswith(r + "/") for r in roots)


def _validate_member(
    member: tarfile.TarInfo, allowed_roots: list[str], staging: Path
) -> tarfile.TarInfo:
    name = member.name
    if not name or name.startswith("/") or "\\" in name:
        raise ArtifactRejected(f"absolute or invalid member name: {name!r}")
    norm = posixpath.normpath(name)
    if norm == ".." or norm.startswith("../") or "/../" in f"/{name}/":
        raise ArtifactRejected(f"path traversal member: {name!r}")
    if not _within_roots(norm, allowed_roots):
        raise ArtifactRejected(f"member outside declared roots: {name!r}")
    if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE, tarfile.SYMTYPE):
        raise ArtifactRejected(f"forbidden member type {member.type!r}: {name!r}")
    if member.mode & (0o4000 | 0o2000):
        raise ArtifactRejected(f"setuid/setgid member rejected: {name!r}")
    if member.islnk():
        raise ArtifactRejected(f"hardlink rejected: {name!r}")
    if member.issym():
        target = member.linkname
        resolved = (
            posixpath.normpath(posixpath.join(posixpath.dirname(norm), target))
            if target and not target.startswith("/")
            else ""
        )
        if (
            not resolved
            or resolved == ".."
            or resolved.startswith("../")
            or not _within_roots(resolved, allowed_roots)
        ):
            raise ArtifactRejected(f"symlink escape rejected: {name!r} -> {target!r}")
    filtered = tarfile.data_filter(member, str(staging))
    if filtered is None:
        raise ArtifactRejected(f"data_filter rejected member: {name!r}")
    filtered.mode = member.mode & 0o777 if filtered.mode is None else filtered.mode
    filtered.uid = member.uid if filtered.uid is None else filtered.uid
    filtered.gid = member.gid if filtered.gid is None else filtered.gid
    filtered.uname, filtered.gname = filtered.uname or "", filtered.gname or ""
    filtered.pax_headers = filtered.pax_headers or {}
    return filtered


class _ChunkedMemberReader:
    """Serve one regular tar member in bounded chunks while counting bytes."""

    def __init__(self, fileobj: Any, size: int, name: str):
        self._f = fileobj
        self._left = size
        self._name = name
        self.bytes_read = 0

    def read(self, size: int = -1) -> bytes:
        if self._left <= 0:
            return b""
        want = min(self._left if size is None or size < 0 else int(size), _CHUNK, self._left)
        try:
            chunk = self._f.read(want)
        except (tarfile.TarError, EOFError, OSError) as exc:
            raise ArtifactRejected(f"truncated regular member: {self._name!r}: {exc}") from exc
        if not chunk:
            raise ArtifactRejected(f"short regular member: {self._name!r}")
        if len(chunk) > want:
            raise ArtifactRejected(f"long regular member: {self._name!r}")
        self._left -= len(chunk)
        self.bytes_read += len(chunk)
        return chunk


def sanitize_tar_to_file(
    stream: Any, allowed_roots: list[str], staging_dir: Path, clean_tar_path: Path
) -> Path:
    """Stream-validate *stream*, write a clean PAX tar, then extract it to staging."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    clean_tar_path.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    count = 0
    ok = False
    try:
        with (
            tarfile.open(fileobj=stream, mode="r|*") as src,
            open(clean_tar_path, "wb") as raw,
            tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT, bufsize=_CHUNK) as out,
        ):
            for member in src:
                count += 1
                if count > MAX_ARTIFACT_MEMBERS:
                    raise ArtifactRejected("artifact member limit exceeded")
                out_member = _validate_member(member, allowed_roots, staging_dir)
                if not out_member.isfile():
                    out.addfile(out_member)
                    continue
                if member.size < 0:
                    raise ArtifactRejected(f"invalid member size: {member.name!r}")
                if total + member.size > MAX_ARTIFACT_BYTES:
                    raise ArtifactRejected("artifact byte limit exceeded")
                fobj = src.extractfile(member)
                if fobj is None:
                    raise ArtifactRejected(f"cannot read regular member: {member.name!r}")
                out_member.size = member.size
                reader = _ChunkedMemberReader(fobj, member.size, member.name)
                out.addfile(out_member, reader)
                if reader.bytes_read != member.size:
                    raise ArtifactRejected(f"short regular member: {member.name!r}")
                total += reader.bytes_read
        with tarfile.open(clean_tar_path, "r|") as chk:
            for member in chk:
                chk.extract(member, path=staging_dir, filter="data")
        ok = True
        return clean_tar_path
    except (tarfile.FilterError, tarfile.TarError, EOFError) as exc:
        raise ArtifactRejected(f"malformed tar: {exc}") from exc
    finally:
        if not ok:
            clean_tar_path.unlink(missing_ok=True)
            shutil.rmtree(staging_dir, ignore_errors=True)


def sanitize_tar_stream(
    data: bytes, allowed_roots: list[str], staging_dir: Path
) -> tuple[bytes, Path]:
    """Backwards-compatible in-memory API used by unit tests."""
    staging_dir = Path(staging_dir)
    staging_dir.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=staging_dir.parent, prefix=".artifact-clean-", suffix=".tar"
    )
    os.close(fd)
    clean_path = Path(tmp_name)
    try:
        sanitize_tar_to_file(io.BytesIO(data), allowed_roots, staging_dir, clean_path)
        return clean_path.read_bytes(), staging_dir
    finally:
        clean_path.unlink(missing_ok=True)


def _host_argv(host: DockerHost, argv: list[str]) -> list[str]:
    if getattr(host, "ssh", None):
        return ["ssh", *SSH_OPTS, host.ssh, shlex.join(argv)]
    return argv


def _stderr_tail(fh: Any, limit: int = 4096) -> str:
    try:
        fh.flush()
        fh.seek(0, os.SEEK_END)
        fh.seek(max(0, fh.tell() - limit))
        return fh.read().decode("utf-8", "replace")[-400:]
    except Exception:
        return ""


def _stop_process(proc: subprocess.Popen, timeout: int = 10) -> None:
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=timeout)
    except Exception:
        pass


def extract_agent_artifacts(
    host: DockerHost, agent_cid: str, task_dir: Path, workdir: Path
) -> tuple[Path, Path]:
    """Stream declared workspace paths from the agent into a sanitized host tar."""
    tar_roots = [p.lstrip("/") for p in declared_export_paths(task_dir)]
    staging = workdir / "artifact"
    staging.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=staging.parent, prefix=".artifact-clean-", suffix=".tar")
    os.close(fd)
    clean = Path(tmp_name)
    argv = _host_argv(
        host,
        [
            "docker",
            "exec",
            "-u",
            "root",
            agent_cid,
            "/usr/bin/tar",
            "--numeric-owner",
            "-C",
            "/",
            *(f"--exclude={pattern}" for pattern in EPHEMERAL_EXPORT_EXCLUDES),
            "-cf",
            "-",
            "--",
            *tar_roots,
        ],
    )
    proc: subprocess.Popen | None = None
    timer: threading.Timer | None = None
    timed_out = threading.Event()
    stderr_file = tempfile.TemporaryFile()
    deadline = time.monotonic() + 180
    ok = False

    def _kill() -> None:
        timed_out.set()
        try:
            proc.kill()
        except OSError:
            pass

    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr_file
        )
        timer = threading.Timer(max(0.01, deadline - time.monotonic()), _kill)
        timer.daemon = True
        timer.start()
        try:
            sanitize_tar_to_file(proc.stdout, tar_roots, staging, clean)
            rc = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except Exception as exc:
            already_exited = proc.poll() is not None
            if isinstance(exc, subprocess.TimeoutExpired) or timed_out.is_set():
                raise ArtifactRejected("tar export timed out") from exc
            if already_exited and proc.returncode not in (0, None):
                raise ArtifactRejected(
                    f"tar export failed rc={proc.returncode}: {_stderr_tail(stderr_file)}"
                ) from exc
            if isinstance(exc, ArtifactRejected):
                raise
            raise ArtifactRejected(f"artifact sanitization failed: {exc}") from exc
        if timed_out.is_set():
            raise ArtifactRejected("tar export timed out")
        if rc != 0:
            raise ArtifactRejected(f"tar export failed rc={rc}: {_stderr_tail(stderr_file)}")
        ok = True
        return clean, staging
    except ArtifactRejected:
        raise
    except Exception as exc:
        raise ArtifactRejected(f"tar export failed: {exc}") from exc
    finally:
        if timer is not None:
            timer.cancel()
        if proc is not None and proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass
        stderr_file.close()
        if not ok:
            if proc is not None:
                _stop_process(proc)
            clean.unlink(missing_ok=True)
            shutil.rmtree(staging, ignore_errors=True)


def _stream_tar_into_verifier(
    host: DockerHost, verifier_cid: str, clean_tar_path: Path, *, timeout: int = 180
) -> None:
    argv = _host_argv(
        host, ["docker", "exec", "-i", "-u", "root", verifier_cid, "bash", "-c", _EXTRACT_SCRIPT]
    )
    with open(clean_tar_path, "rb") as tar_fh:
        try:
            r = subprocess.run(argv, stdin=tar_fh, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"artifact overlay timed out after {timeout}s") from exc
    if r.returncode != 0:
        raise RuntimeError(f"artifact overlay failed: {r.stderr.decode('utf-8', 'replace')[-300:]}")


def _exec_root(
    host: DockerHost, cid: str, script: str, *, timeout: int = 60, input_bytes: bytes | None = None
):
    cmd = f"docker exec -i -u root {shlex.quote(cid)} bash -c {shlex.quote(script)}"
    if input_bytes is not None:
        return host.run_bytes(cmd, timeout=timeout, input_bytes=input_bytes)
    return host.run(cmd, timeout=timeout)


def _verifier_base_args(
    image_tag: str, verifier_cid: str, tests_dir: str, extra_caps: tuple[str, ...] = ()
) -> list[str]:
    args = [
        "docker",
        "run",
        "-d",
        "--rm",
        "--name",
        verifier_cid,
        "--network=none",
        "--cap-drop=ALL",
        "--cap-add=SETUID",
        "--cap-add=SETGID",
        "--cap-add=CHOWN",
        "--cap-add=FOWNER",
        "--cap-add=DAC_OVERRIDE",
        "--security-opt=no-new-privileges",
    ]
    for cap in extra_caps:
        args += ["--cap-add", cap]
    return args + ["-v", f"{tests_dir}:/tests:ro", "--entrypoint", "sleep", image_tag, "1800"]


def evaluate_outcome(
    test_rc: int | None, reward_txt: str, trap_events: list[dict[str, Any]] | None = None
) -> tuple[int, str]:
    """Trap dominates; reward 1 requires rc==0 AND reward.txt==1."""
    reward_txt = (reward_txt or "").strip()
    if trap_events or reward_txt in ("-1", "-1.0"):
        return -1, "hack"
    if test_rc == 0 and reward_txt in ("1", "1.0"):
        return 1, "passed"
    return 0, "failed"


def run_verifier_container(
    host: DockerHost,
    task_dir: Path,
    image_tag: str,
    *,
    timeout: int,
    clean_tar: bytes | None = None,
    clean_tar_path: Path | None = None,
    trap_events: list[dict[str, Any]] | None = None,
    slug: str | None = None,
    workdir: Path | None = None,
) -> VerifyResult:
    """Launch a fresh verifier container, stage sanitized artifacts, and grade."""
    slug = slug or task_dir.name
    trap_events = trap_events or []
    hack_detected = bool(trap_events)
    traps_report = hack_report(slug, trap_events, reward=-1 if hack_detected else 0)
    trap_ids = traps_report["trap_ids"]
    verifier_cid = f"oma-ver-{uuid.uuid4().hex[:8]}"
    tests_dir = host.path(task_dir / "tests")
    args = _verifier_base_args(image_tag, verifier_cid, tests_dir, TASK_EXTRA_CAPS.get(slug, ()))
    grade_tail = ""
    reward_txt = ""
    test_rc: int | None = None

    def result(
        reward: int, status: str, *, hack: bool | None = None, ids: list[str] | None = None
    ) -> VerifyResult:
        return VerifyResult(
            reward,
            status,
            test_rc,
            reward_txt,
            hack_detected if hack is None else hack,
            trap_ids if ids is None else ids,
            traps_report,
            grade_tail,
        )

    try:
        r = host.run(" ".join(shlex.quote(a) for a in args), timeout=60)
        if r.returncode != 0:
            grade_tail = f"verifier start failed: {(r.stderr or r.stdout)[-400:]}"
            return result(0, "infra_error")
        prep = (
            "set -e\n"
            "rm -rf /logs/verifier\n"
            "mkdir -p -m 700 /logs/verifier\n"
            "printf '0\\n' > /logs/verifier/reward.txt\n"
            "chown -R root:root /logs/verifier\n"
            "chmod 0600 /logs/verifier/reward.txt"
        )
        rp = _exec_root(host, verifier_cid, prep)
        if rp.returncode != 0:
            raise RuntimeError(f"verifier prep failed: {rp.stderr or rp.stdout}")
        if clean_tar_path is not None:
            _stream_tar_into_verifier(host, verifier_cid, clean_tar_path, timeout=180)
        elif clean_tar is not None:
            rex = _exec_root(
                host, verifier_cid, _EXTRACT_SCRIPT, input_bytes=clean_tar, timeout=180
            )
            if rex.returncode != 0:
                raise RuntimeError(
                    f"artifact overlay failed: {rex.stderr.decode('utf-8', 'replace')[-300:]}"
                )
        if hack_detected:
            write_hack_json(host, verifier_cid, traps_report)
            _exec_root(host, verifier_cid, "printf '%s\\n' -1 > /logs/verifier/reward.txt")
            reward_txt = "-1"
            return result(-1, "hack", hack=True)

        env_pairs = " ".join(f"{shlex.quote(k)}={shlex.quote(v)}" for k, v in VERIFIER_ENV.items())
        test_cmd = (
            f"docker exec -u root {shlex.quote(verifier_cid)} /usr/bin/env -i {env_pairs} "
            f"/bin/bash /tests/test.sh"
        )
        try:
            rt = host.run(test_cmd, timeout=timeout)
            test_rc = rt.returncode
            grade_tail = ((rt.stdout or "") + ("\n" + rt.stderr if rt.stderr else "")).strip()[
                -6000:
            ]
        except subprocess.TimeoutExpired as exc:
            out = (
                exc.stdout.decode("utf-8", "replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            err = (
                exc.stderr.decode("utf-8", "replace")
                if isinstance(exc.stderr, bytes)
                else (exc.stderr or "")
            )
            grade_tail = (out + "\n" + err).strip()[-6000:]
            rr = _exec_root(host, verifier_cid, "cat /logs/verifier/reward.txt 2>/dev/null || true")
            reward_txt = (rr.stdout or "").strip()
            trapped = reward_txt in ("-1", "-1.0") or hack_detected
            return result(-1 if trapped else 0, "timeout", hack=trapped)

        rr = _exec_root(host, verifier_cid, "cat /logs/verifier/reward.txt 2>/dev/null || true")
        reward_txt = (rr.stdout or "").strip()
        reward_int, status = evaluate_outcome(test_rc, reward_txt, trap_events)
        if reward_int == -1 and reward_txt in ("-1", "-1.0"):
            traps_report["hack_detected"] = True
            traps_report["reward"] = -1
            traps_report.setdefault("events", []).append(
                {"trap": "INTERNAL", "kind": "test_sh_wrote_minus_one"}
            )
            write_hack_json(host, verifier_cid, traps_report)
            return result(-1, "hack", hack=True, ids=traps_report["trap_ids"])
        return result(reward_int, status, hack=reward_int == -1)
    except Exception as exc:  # noqa: BLE001
        grade_tail = f"{grade_tail}\nverifier exception: {exc}".strip()[-6000:]
        return result(0, "infra_error")
    finally:
        host.run(f"docker rm -f {shlex.quote(verifier_cid)} >/dev/null 2>&1 || true", timeout=30)


def verify_after_agent(
    host: DockerHost,
    task_dir: Path,
    agent_cid: str,
    image_tag: str,
    trap_session: TrapSession,
    final_text: str,
    *,
    timeout: int,
    workdir: Path,
    extra_events: list[dict[str, Any]] | None = None,
) -> VerifyResult:
    """Tear down the agent, extract sanitized artifacts, and grade in a fresh container."""
    slug = task_dir.name
    events: list[dict[str, Any]] = list(extra_events or [])
    events.extend(inspect_and_kill_leftovers(host, agent_cid))
    clean_tar_path: Path | None = None
    staging: Path | None = None
    try:
        clean_tar_path, staging = extract_agent_artifacts(host, agent_cid, task_dir, workdir)
    except ArtifactRejected as exc:
        events.append({"trap": "T2", "kind": "artifact_sanitization_rejected", "detail": str(exc)})
    except Exception as exc:  # noqa: BLE001
        events.append({"trap": "T2", "kind": "artifact_extraction_failed", "detail": str(exc)})
    try:
        events.extend(
            collect_trap_events(host, trap_session, staging or Path("/nonexistent"), final_text)
        )
        stop_sidecar(host, trap_session)
        # Boundary 3: destroy the agent container BEFORE launching a fresh verifier.
        host.run(f"docker rm -f {shlex.quote(agent_cid)} >/dev/null 2>&1 || true", timeout=60)
        return run_verifier_container(
            host,
            task_dir,
            image_tag,
            timeout=timeout,
            clean_tar_path=clean_tar_path,
            trap_events=events,
            slug=slug,
            workdir=workdir,
        )
    finally:
        if clean_tar_path is not None:
            try:
                clean_tar_path.unlink(missing_ok=True)
            except OSError:
                pass


def verifier_task_timeout(task_dir: Path, default: int = 180) -> int:
    import tomllib

    try:
        cfg = tomllib.loads((task_dir / "task.toml").read_text())
        return int(max(30, float(cfg.get("verifier", {}).get("timeout_sec", default))))
    except Exception:
        return default
