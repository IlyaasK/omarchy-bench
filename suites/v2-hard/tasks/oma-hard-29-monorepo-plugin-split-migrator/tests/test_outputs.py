import json, os, sys, subprocess
from pathlib import Path
import pytest

PROJECT = Path("/home/omarchy/monorepo-plugin-split-migrator")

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


import shutil


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()


def fixture(d):
    src = d / "input"
    src.mkdir()
    git(src, "init", "-q", "-b", "main")
    git(src, "config", "user.name", "Z ł")
    git(src, "config", "user.email", "fixture@example.test")
    git(src, "config", "commit.gpgsign", "false")

    def commit(subject, body=None):
        git(src, "add", ".")
        git(src, "commit", "-qm", subject, *(["-m", body] if body else []))

    (src / "NOTES").write_text("v1")
    commit("setup")
    for n in ("clock", "mail", "tray"):
        p = src / "tools" / n
        p.mkdir(parents=True)
        manifest = dict(
            id="fixture." + n,
            name="Hé " + n,
            version="1.0",
            schemaVersion=1,
            kinds=["panel"],
            entryPoints={"panel": f"tools/{n}/Panel.qml"},
        )
        (p / "manifest.json").write_text(json.dumps(manifest, indent=2))
        (p / "Panel.qml").write_text("import QtQuick\nItem {}\n")
        (p / "hook").write_bytes(b"#!/bin/sh\n")
        (p / "hook").chmod(0o755)
    commit("plugins", "multiline\nmetadata")
    git(src, "branch", "side")
    (src / "tools/clock/Panel.qml").write_text("Item { property int v: 4 }")
    commit("clock on main")
    git(src, "switch", "-q", "side")
    (src / "tools/clock/notes").write_bytes(b"\0hi")
    (src / "tools/mail/a b").write_text("mail")
    commit("topic edits")
    git(src, "switch", "-q", "main")
    git(src, "merge", "-q", "--no-ff", "side", "-m", "integrate")
    (src / "NOTES").write_text("v2")
    commit("packaging")
    (src / "NOTES").write_text("unsaved")
    return src


def invoke(src, dest, ok=True):
    p = subprocess.run(
        [
            sys.executable,
            "migrate.py",
            src,
            dest,
            "tools/clock",
            "tools/mail",
            "tools/tray",
        ],
        cwd=PROJECT,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert (p.returncode == 0) == ok, p.stderr


def test_projected_dag_and_snapshots(tmp_path):
    src = fixture(tmp_path)
    before = git(src, "status", "--porcelain")
    ref = git(src, "rev-parse", "HEAD")
    a = tmp_path / "a"
    b = tmp_path / "b"
    invoke(src, a)
    invoke(src, b)
    assert (a / "snapshots.json").read_bytes() == (b / "snapshots.json").read_bytes()
    meta = json.loads((a / "snapshots.json").read_text())
    for name, expected in [
        ("clock", ["plugins", "clock on main", "topic edits", "integrate"]),
        ("mail", ["plugins", "topic edits", "integrate"]),
        ("tray", ["plugins"]),
    ]:
        repo = a / name
        assert git(repo, "branch", "--show-current") == "main"
        assert sorted(git(repo, "log", "--format=%s").splitlines()) == sorted(expected)
        assert meta[name] == dict(
            source=ref,
            commit=git(repo, "rev-parse", "HEAD"),
            tree=git(repo, "rev-parse", "HEAD^{tree}"),
        )
        assert git(repo, "ls-files", "-s", "hook").startswith("100755 ")
        assert not (repo / "tools").exists()
        subprocess.run(["omarchy-plugin-validate", repo], check=True)
        for rev in git(repo, "rev-list", "HEAD").splitlines():
            raw = subprocess.check_output(
                ["git", "-C", repo, "show", rev + ":manifest.json"]
            )
            m = json.loads(raw)
            assert m["entryPoints"] == {"panel": "Panel.qml"}
            assert (
                raw
                == (
                    json.dumps(
                        m, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    )
                    + "\n"
                ).encode()
            )
            subj = git(repo, "show", "-s", "--format=%s", rev)
            orig = next(
                x
                for x in git(src, "rev-list", "HEAD").splitlines()
                if git(src, "show", "-s", "--format=%s", x) == subj
            )
            assert git(
                repo, "show", "-s", "--format=%an|%ae|%ai|%cn|%ce|%ci|%B", rev
            ) == git(src, "show", "-s", "--format=%an|%ae|%ai|%cn|%ce|%ci|%B", orig)
        if name == "clock":
            assert [
                git(repo, "log", "-1", "--format=%s", "HEAD^" + str(i)) for i in [1, 2]
            ] == ["clock on main", "topic edits"]
            assert (repo / "notes").read_bytes() == b"\0hi"
    assert (
        git(src, "status", "--porcelain") == before
        and git(src, "rev-parse", "HEAD") == ref
    )


def test_failed_validation_does_not_publish(tmp_path):
    src = fixture(tmp_path)
    m = src / "tools/tray/manifest.json"
    data = json.loads(m.read_text())
    data["id"] = "omarchy.reserved"
    m.write_text(json.dumps(data))
    git(src, "add", str(m))
    git(src, "commit", "-qm", "invalid")
    dest = tmp_path / "candidate"
    invoke(src, dest, False)
    assert not dest.exists()
