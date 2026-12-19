import json, os, sys, subprocess
from pathlib import Path
import pytest

PROJECT = Path("/home/omarchy/notification-center-ipc")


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


import time, threading, concurrent.futures, contextlib, itertools, socket


def encode(value):
    return (json.dumps(value, ensure_ascii=False) + "\n").encode()


class Client:
    def __init__(self, path, timeout=4):
        self.conn = socket.socket(socket.AF_UNIX)
        self.conn.settimeout(timeout)
        self.conn.connect(str(path))
        self.reader = self.conn.makefile("rb")
        self.ids = itertools.count(1)

    def receive(self):
        raw = self.reader.readline()
        if not raw:
            raise EOFError("service closed connection")
        return json.loads(raw)

    def call(self, method, **params):
        i = next(self.ids)
        self.conn.sendall(encode(dict(jsonrpc="2.0", method=method, params=params, id=i)))
        reply = self.receive()
        if reply.get("id") != i:
            raise ValueError("unexpected response id")
        if "error" in reply:
            raise ValueError(reply["error"])
        return reply["result"]

    def close(self):
        self.reader.close()
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


@contextlib.contextmanager
def daemon(base, capacity):
    sock = base / "sock"
    sock.unlink(missing_ok=True)
    p = subprocess.Popen(
        ["/usr/bin/python3", "-I", "-P", "-B", "/tests/candidate_runner.py", str(PROJECT),
         "server.py", str(sock), str(base / "state"), str(capacity)],
        cwd="/tmp",
    )
    try:
        until = time.monotonic() + 5
        while not sock.exists():
            assert p.poll() is None and time.monotonic() < until
            time.sleep(0.01)
        yield sock
    finally:
        p.kill()
        p.wait(timeout=3)


def test_retention_and_dnd_on_restart(tmp_path):
    with daemon(tmp_path, 7) as s, Client(s) as c:
        for i in range(19):
            assert c.call("notify", app=str(i % 4), body=f'<b>ł & "{i}"') == i + 1
        c.call("dnd", enabled=True)
    with daemon(tmp_path, 7) as s, Client(s) as c:
        assert c.call("notify", app="bg", body="ignored") is None
        assert c.call("notify", app="em", body="now", urgency="critical") == 20
        groups = c.call("groups")
        assert sorted(r["id"] for v in groups.values() for r in v) == list(
            range(14, 21)
        )
        for app, rows in groups.items():
            assert [r["id"] for r in rows] == sorted(r["id"] for r in rows)
            for r in rows:
                assert r["app"] == app
                if app != "em":
                    assert r["body"] == f'&lt;b&gt;ł &amp; "{r["id"] - 1}"'


def test_live_fanout_under_backpressure(tmp_path):
    with (
        daemon(tmp_path, 2) as s,
        Client(s) as stalled,
        Client(s, 8) as live,
        Client(s) as publisher,
    ):
        stalled.call("subscribe")
        live.call("subscribe")

        def consume():
            return [live.receive()["params"]["id"] for _ in range(120)]

        def publish(k):
            with Client(s) as c:
                return [
                    c.call("notify", app=str(k), body="ą" * 5000) for i in range(30)
                ]

        with concurrent.futures.ThreadPoolExecutor(5) as pool:
            future = pool.submit(consume)
            assert sorted(
                x for group in pool.map(publish, range(4)) for x in group
            ) == list(range(1, 121))
            assert future.result() == list(range(1, 121))
        publisher.conn.sendall(b"{missing}\n")
        assert "error" in publisher.receive()
        assert publisher.call("groups")


def test_batched_rpc_keeps_intermediate_events(tmp_path):
    with daemon(tmp_path, 8) as s, Client(s, 2) as live, Client(s) as publisher:
        assert live.call("subscribe")
        publisher.conn.sendall(
            b"".join(
                encode(
                    dict(
                        jsonrpc="2.0",
                        method="notify",
                        id=i,
                        params=dict(app="burst", body=str(i)),
                    )
                )
                for i in range(24)
            )
        )
        assert [publisher.receive()["result"] for i in range(24)] == list(range(1, 25))
        assert [live.receive()["params"]["id"] for i in range(24)] == list(range(1, 25))
