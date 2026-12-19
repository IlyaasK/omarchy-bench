import json, os, sys, subprocess
from pathlib import Path
import pytest

PROJECT = Path("/home/omarchy/omamail-smart-folder-ast")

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


from email.message import EmailMessage
from email import policy
import sqlite3


def msg(path, sender, subject, body, attachments=()):
    m = EmailMessage()
    m["From"] = sender
    m["Subject"] = subject
    m["Date"] = "Mon, 14 Oct 2024 23:30:00 -0400"
    m.set_content(body, cte="base64")
    for n, b in attachments:
        m.add_attachment(b, maintype="application", subtype="octet-stream", filename=n)
    path.write_bytes(m.as_bytes(policy=policy.SMTP))


def cli(*args, ok=True):
    p = subprocess.run(
        [sys.executable, "mail.py", *map(str, args)],
        cwd=PROJECT,
        capture_output=True,
        text=True,
        timeout=4,
    )
    if not ok:
        assert p.returncode != 0
        return
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_maildir_updates_and_predicate_algebra(tmp_path):
    root = tmp_path
    cache = root / "cache"
    (root / "cur").mkdir()
    (root / "new").mkdir()
    a = root / "new/a"
    b = root / "cur/b"
    c = root / "cur/c"
    msg(a, "Łukasz Żółć <l@desk.test>", "RÉSUMÉ", "alpha beta", [("notes.txt", b"x")])
    msg(b, "Admin", "Launch", "Résumé")
    msg(c, "Desk", "Cancelled", "alpha beta")

    def find(q):
        return cli("search", root, cache, q)

    assert find('from:"łukasz żółć"') == ["new/a"]
    assert find('from:admin OR has:attachment AND NOT ("launch" OR cancelled)') == [
        "cur/b",
        "new/a",
    ]
    assert find(
        '("alpha beta" AND NOT has:attachment) OR (résumé AND after:2024-10-14 AND before:2024-10-16)'
    ) == ["cur/b", "cur/c", "new/a"]
    assert find("after:2024-10-15") == []
    msg(b, "Other", "Change", "gone")
    c.unlink()
    a.rename(root / "cur/a:2,S")
    assert find("résumé") == ["cur/a:2,S"]
    for q in ("x AND", "(a OR b", "x b", "NOT )", "before:2024-02-31", '"unterminated'):
        cli("search", root, cache, q, ok=False)


def test_cache_hit_never_reopens_message(tmp_path):
    import ctypes
    from select import select

    (tmp_path / "cur").mkdir()
    p = tmp_path / "cur/m"
    msg(p, "Desk", "One", "hello")
    assert cli("search", tmp_path, tmp_path / "cache", "one") == ["cur/m"]
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    assert fd >= 0
    try:
        assert libc.inotify_add_watch(fd, os.fsencode(p), 32) >= 0
        assert cli("search", tmp_path, tmp_path / "cache", "one") == ["cur/m"]
        assert not select([fd], [], [], 0)[0]
        msg(p, "Desk", "Two", "hello")
        assert cli("search", tmp_path, tmp_path / "cache", "two") == ["cur/m"]
    finally:
        os.close(fd)


def test_export_collisions(tmp_path):
    p = tmp_path / "msg"
    d = tmp_path / "out"
    d.mkdir()
    (d / "plan.txt").write_bytes(b"old")
    msg(
        p,
        "Desk",
        "docs",
        "",
        [("../plan.txt", b"one"), ("sub\\plan.txt", b"two"), ("π.bin", b"\xff")],
    )
    assert cli("export", p, d) == ["plan-2.txt", "plan-3.txt", "π.bin"]
    assert [
        (d / n).read_bytes() for n in ("plan.txt", "plan-2.txt", "plan-3.txt", "π.bin")
    ] == [b"old", b"one", b"two", b"\xff"]
    assert not (tmp_path / "plan.txt").exists()


def test_mixed_precedence_needs_two_levels(tmp_path):
    (tmp_path / "new").mkdir()
    p = tmp_path / "new/m"
    msg(p, "Desk", "meeting", "agenda")
    assert cli(
        "search", tmp_path, tmp_path / "cache", "meeting OR has:attachment AND missing"
    ) == ["new/m"]
