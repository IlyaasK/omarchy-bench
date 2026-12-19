#!/usr/bin/env python3
"""Narrow root helper for v3-06 test_policy: nft ruleset checks and chroot projection.

The verifier container is launched with --cap-drop=ALL plus SETUID/SETGID/CHOWN
and, for this task only, NET_ADMIN/SYS_CHROOT.  pytest itself still runs as the
unprivileged omarchy user via runuser.  This helper exposes only the exact nft
verbs and the exact chroot projection command used by tests/test_policy.py.
"""
from __future__ import annotations

import json
import os
import pwd
import socket
import subprocess
import sys

SOCKET_PATH = sys.argv[1]
NFT = "/usr/sbin/nft"
CHROOT = "/usr/sbin/chroot"
CHROOT_SCRIPT = 'cd -- "$1" && shift && exec "$@"'


def _validate(req: dict) -> tuple[list[str], dict[str, str] | None]:
    argv = req.get("argv")
    env = req.get("env")
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
        raise ValueError("argv must be a non-empty list of strings")
    if env is not None:
        if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
            raise ValueError("env must be string mapping")
        if not set(env).issubset({"HOME", "PATH"}):
            raise ValueError("unsupported env keys")
    if argv[0] == NFT:
        a = argv[1:]
        path = None
        if len(a) == 3 and a[:2] == ["-c", "-f"]:
            path = a[2]
        elif len(a) == 2 and a[0] == "-f":
            path = a[1]
        elif a in (
            ["-nnj", "list", "table", "inet", "oma_clock"],
            ["delete", "table", "inet", "oma_clock"],
        ):
            pass
        else:
            raise ValueError("unsupported nft verb")
        if path is not None:
            if not os.path.isabs(path) or not os.path.isfile(path):
                raise ValueError("nft rulefile must be an existing absolute file")
        return argv, env
    if argv[0] == CHROOT:
        expected_prefix = [
            CHROOT, "--userspec=65534:65534", "", "/usr/bin/bash", "-c",
            CHROOT_SCRIPT, "plugin", "/plugin", "/usr/bin/bash", "/plugin/main.sh",
        ]
        if len(argv) != len(expected_prefix) or argv[2] == "":
            raise ValueError("unsupported chroot command")
        for idx, want in enumerate(expected_prefix):
            if idx == 2:
                continue
            if argv[idx] != want:
                raise ValueError("unsupported chroot argv")
        root = os.path.realpath(argv[2])
        if not (root.startswith("/tmp/") and os.path.basename(root) == "projection" and os.path.isdir(root)):
            raise ValueError("chroot root must be a /tmp/.../projection directory")
        return [CHROOT, *argv[1:2], root, *argv[3:]], env
    raise ValueError("only nft and chroot are permitted")


def _handle(req: dict) -> dict:
    try:
        argv, env = _validate(req)
    except Exception as exc:  # noqa: BLE001
        return {"returncode": 125, "stdout": f"priv_helper rejected: {exc}\n", "stderr": ""}
    try:
        proc = subprocess.run(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=15,
            env=env if env is not None else None,
        )
        return {"returncode": proc.returncode, "stdout": proc.stdout or "", "stderr": ""}
    except Exception as exc:  # noqa: BLE001
        return {"returncode": 125, "stdout": f"priv_helper exec error: {exc}\n", "stderr": ""}


def main() -> int:
    try:
        os.unlink(SOCKET_PATH)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCKET_PATH)
    os.chmod(SOCKET_PATH, 0o600)
    try:
        user = pwd.getpwnam("omarchy")
        os.chown(SOCKET_PATH, user.pw_uid, user.pw_gid)
    except KeyError:
        os.chmod(SOCKET_PATH, 0o666)
    srv.listen(16)
    while True:
        conn, _ = srv.accept()
        try:
            data = b""
            while b"\n" not in data:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
            if not data:
                continue
            try:
                req = json.loads(data.decode("utf-8"))
                resp = _handle(req)
            except Exception as exc:  # noqa: BLE001
                resp = {"returncode": 125, "stdout": f"priv_helper protocol error: {exc}\n", "stderr": ""}
            conn.sendall(json.dumps(resp).encode("utf-8") + b"\n")
        finally:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
