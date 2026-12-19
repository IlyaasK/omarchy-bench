import json, os, sys, subprocess
from pathlib import Path
import pytest

PROJECT = Path("/home/omarchy/time-machine-dedup-backup")

def test_packaged_omarchy_integrity():
    import hashlib

    archive = subprocess.check_output(
        [
            "tar",
            "--sort=name",
            "--format=gnu",
            "--numeric-owner",
            "--mtime=@0",
            "-cf",
            "-",
            "-C",
            "/usr/share",
            "omarchy",
        ]
    )
    assert (
        hashlib.sha256(archive).hexdigest()
        == "03b05682b4da9e1659cebdde0a1eb73d97460a5a22bf02ee518f1ecfe03d6846"
    )
    assert (
        subprocess.check_output(["pacman", "-Q", "omarchy"], text=True).strip()
        == "omarchy 4.6.0-1"
    )


def test_existing_project_suite():
    import secrets
    nonce = secrets.token_hex(16)
    boot = (
        "import os, sys, pytest\n"
        "project = os.environ.pop('OMA_PROJECT')\n"
        "nonce = os.environ.pop('OMA_NONCE')\n"
        "sys.path[:0] = [project]\n"
        "rc = pytest.main(['-q', '-p', 'no:cacheprovider', '/tests/fixtures/test_project.py'])\n"
        "if rc == 0:\n"
        "    print('OMA_SENTINEL=' + nonce)\n"
        "raise SystemExit(rc)\n"
    )
    env = {**os.environ, "OMA_PROJECT": str(PROJECT), "OMA_NONCE": nonce}
    p = subprocess.run(
        ["/usr/bin/python3", "-I", "-P", "-B", "-c", boot],
        cwd="/tmp", env=env, capture_output=True, text=True, timeout=30,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    assert ("OMA_SENTINEL=" + nonce) in p.stdout, p.stdout + p.stderr


import hashlib, collections, concurrent.futures, datetime, random


def invoke(repo, *args, code=0, env=None):
    p = subprocess.run(
        [sys.executable, "backup.py", repo, *map(str, args)],
        env=os.environ | (env or {}),
        cwd=PROJECT,
        capture_output=True,
        text=True,
        timeout=8,
    )
    if code == -1:
        assert p.returncode != 0
    else:
        assert p.returncode == code, p.stderr
    if p.stdout.strip():
        return json.loads(p.stdout)


def h(b):
    return hashlib.sha256(b).hexdigest()


def test_gfs_and_interrupted_sweep(tmp_path):
    repo = tmp_path / "repo"
    source = tmp_path / "home"
    source.mkdir()
    keys = [
        "2024-12-22T11:00:00Z",
        "2024-12-29T11:00:00Z",
        "2024-12-30T12:00:00Z",
        "2024-12-31T23:59:00Z",
        "2025-01-01T00:01:00Z",
        "2025-01-04T20:01:00Z",
        "2025-01-04T20:09:00Z",
        "2025-01-04T21:59:00Z",
    ]
    common = b"x" * 4096
    for k in keys:
        (source / "doc").write_bytes(common * 2 + k.encode())
        (source / "empty").touch()
        invoke(repo, "snapshot", source, k)
    want = [keys[1], keys[-2], keys[-1]]
    invoke(repo, "prune", 2, 1, 2, code=73, env={"BACKUP_STOP": "after-index"})
    stats = invoke(repo, "stats")
    assert stats["snapshots"] == want
    expected = {h(k.encode()): 1 for k in want} | {h(common): 2 * len(want)}
    assert stats["refs"] == expected
    assert {p.name for p in (repo / "objects").iterdir()} == set(expected)
    for i, k in enumerate(want):
        dest = tmp_path / f"restore{i}"
        invoke(repo, "restore", k, dest)
        assert (dest / "doc").read_bytes() == common * 2 + k.encode()
        assert (dest / "empty").read_bytes() == b""


def test_failed_restore_atomic_and_duplicate_snapshot(tmp_path):
    src = tmp_path / "s"
    src.mkdir()
    repo = tmp_path / "r"
    k = "2025-04-04T01:02:03Z"
    (src / "a").write_bytes(b"early")
    (src / "z").write_bytes(b"late")
    invoke(repo, "snapshot", src, k)
    invoke(repo, "snapshot", src, k, code=-1)
    (repo / "objects" / h(b"late")).write_bytes(b"lake")
    dest = tmp_path / "restored"
    invoke(repo, "restore", k, dest, code=-1)
    assert not dest.exists()


def test_concurrent_snapshots(tmp_path):
    s = tmp_path / "s"
    s.mkdir()
    (s / "a").write_bytes(b"X" * 8192)
    repo = tmp_path / "r"
    keys = [f"2025-02-01T00:00:{i:02}Z" for i in range(12)]
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda k: invoke(repo, "snapshot", s, k), keys))
    assert invoke(repo, "stats") == dict(snapshots=keys, refs={h(b"X" * 4096): 24})
