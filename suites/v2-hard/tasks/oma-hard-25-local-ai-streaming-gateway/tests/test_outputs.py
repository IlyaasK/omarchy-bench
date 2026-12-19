import json, os, sys, subprocess
from pathlib import Path
import pytest

PROJECT = Path("/home/omarchy/local-ai-streaming-gateway")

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


import contextlib, threading, urllib.request, urllib.error, time, http.client, concurrent.futures, select
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@contextlib.contextmanager
def upstream(fn):
    calls = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append(
                (
                    self.path,
                    json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                )
            )
            try:
                fn(self)
            except (ConnectionError, OSError):
                pass

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{srv.server_port}", calls
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()


@contextlib.contextmanager
def gateway(path, urls, cap=20, timeout=0.6):
    k = path / "keys"
    k.write_text(json.dumps({"a": "fixture-a", "b": "fixture-b"}))
    k.chmod(0o600)
    cfg = dict(
        port=0,
        keys_file=str(k),
        capacity=cap,
        refill_per_second=0,
        timeout=timeout,
        models={"local": dict(model="backend", upstreams=urls)},
    )
    c = path / "cfg"
    c.write_text(json.dumps(cfg))
    p = subprocess.Popen(
        [sys.executable, "gateway.py", str(c)],
        cwd=PROJECT,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert select.select([p.stdout], [], [], 5)[0]
        yield int(p.stdout.readline())
    finally:
        p.terminate()
        p.wait(timeout=4)


def request(port, key="fixture-a", model="local"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    conn.request(
        "POST",
        "/v1/chat/completions",
        json.dumps(dict(model=model, messages=[], stream=True)),
        {"Authorization": "Bearer " + key},
    )
    return conn, conn.getresponse()


def read(port, *args):
    c, r = request(port, *args)
    try:
        return r.status, r.read()
    finally:
        c.close()


def headers(h, code, ctype):
    h.send_response(code)
    h.send_header("Content-Type", ctype)
    h.end_headers()


def test_failover_exact_stream_and_commit_boundary(tmp_path):
    gate = threading.Event()

    def warm(h):
        headers(h, 503, "application/json")

    def slow(h):
        headers(h, 200, "text/event-stream")
        time.sleep(1.5)

    def stream(h):
        headers(h, 200, "text/event-stream")
        for s in [b": ping\r\nda", b"ta: \xc3", b"\xa9\r\ndata:two\r\n\r\n"]:
            h.wfile.write(s)
            h.wfile.flush()
        gate.wait(3)
        h.wfile.write(b"data: [DONE]\n\ndata: unfinished")

    with (
        upstream(warm) as a,
        upstream(slow) as b,
        upstream(stream) as d,
        gateway(tmp_path, [a[0], b[0], d[0]]) as port,
    ):
        c, r = request(port)
        try:
            assert r.status == 200 and r.fp.readline() == b"data: \xc3\xa9\n"
            assert r.fp.readline() == b"data: two\n" and r.fp.readline() == b"\n"
            gate.set()
            assert r.read() == b"data: [DONE]\n\n"
        finally:
            gate.set()
            c.close()
        for _, calls in (a, b, d):
            assert calls == [
                (
                    "/v1/chat/completions",
                    dict(model="backend", messages=[], stream=True),
                )
            ]


def test_late_timeout_does_not_duplicate(tmp_path):
    def late(h):
        headers(h, 200, "text/event-stream")
        h.wfile.write(b"data: one\n\n")
        h.wfile.flush()
        time.sleep(1.4)

    with (
        upstream(late) as a,
        upstream(late) as b,
        gateway(tmp_path, [a[0], b[0]]) as port,
    ):
        assert read(port) == (200, b"data: one\n\n")
        assert len(a[1]) == 1 and not b[1]


def test_auth_budget_and_startup(tmp_path):
    def ok(h):
        headers(h, 200, "application/json")
        h.wfile.write(b"{}")

    with upstream(ok) as a, gateway(tmp_path, [a[0]], 3) as port:
        assert (
            read(port, "bad")[0] == 401 and read(port, "fixture-b", "absent")[0] == 404
        )
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            codes = list(pool.map(lambda i: read(port)[0], range(9)))
        assert sorted(codes) == [200] * 3 + [429] * 6
        assert read(port, "fixture-b") == (200, b"{}")
    (tmp_path / "keys").chmod(0o644)
    assert (
        subprocess.run(
            [sys.executable, "gateway.py", tmp_path / "cfg"], cwd=PROJECT, timeout=2
        ).returncode
        != 0
    )


def test_refill_clock_and_ceiling():
    import secrets
    nonce = secrets.token_hex(16)
    program = """import sys
sys.path[:0] = [sys.argv[1]]
from quota import Quotas
t = [10]
q = Quotas(1, 0.25, lambda: t[0])
assert q.admit("a")
t[0] += 3
assert not q.admit("a")
t[0] += 1
assert q.admit("a")
t[0] += 20
assert q.admit("a") and not q.admit("a") and q.admit("b")
print("OMA_SENTINEL=" + sys.argv[2])
"""
    proc = subprocess.run(
        ["/usr/bin/python3", "-I", "-P", "-B", "-c", program, str(PROJECT), nonce],
        cwd="/tmp", capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert ("OMA_SENTINEL=" + nonce) in proc.stdout, proc.stdout + proc.stderr


def test_all_upstreams_warming(tmp_path):
    def warm(h):
        headers(h, 503, "application/json")

    with (
        upstream(warm) as a,
        upstream(warm) as b,
        gateway(tmp_path, [a[0], b[0]]) as port,
    ):
        assert read(port)[0] == 502
        assert len(a[1]) == len(b[1]) == 1
