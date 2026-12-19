import json, os, sys, signal, subprocess, time, threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pytest

APP = Path("/home/omarchy/market-plugin")
CLI = APP / "pluginctl"

def start(root, op, **fields):
    return subprocess.Popen([CLI, "--root", root, json.dumps(dict(fields, op=op))],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

def rpc(root, op, *, ok=True, **fields):
    proc = start(root, op, **fields)
    out, err = proc.communicate(timeout=10)
    assert bool(proc.returncode == 0) == ok, (out, err)
    reply = json.loads(out)
    assert reply["ok"] == ok, reply
    return reply.get("result")

def get(root, name):
    return json.loads((root / name).read_bytes())

def seed(root, name, value):
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value))

def test_example_session(tmp_path):
    import shutil
    fixture = Path("/tests/fixtures")
    assert (fixture / "panel-events.jsonl").is_file(), "pristine event fixture missing"
    session = tmp_path / "session"
    shutil.copytree(fixture, session)
    requests = (session / "panel-events.jsonl").read_text()
    lines = [line for line in requests.splitlines() if line.strip()]
    assert len(lines) >= 1, "pristine panel-events fixture must contain >=1 request"
    child = subprocess.run([CLI, "--root", session], input="\n".join(lines) + "\n", text=True,
                           capture_output=True, timeout=12)
    replies = [json.loads(line) for line in child.stdout.splitlines()]
    assert child.returncode == 0, (child.stdout, child.stderr)
    assert len(replies) == len(lines) and all(r["ok"] for r in replies)

def test_panel_regressions(tmp_path):
    result = subprocess.run(
        ["/usr/bin/python3", "-I", "-P", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "/tests/test_panel_regressions.py"],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


import hashlib, os, stat
from pathlib import Path

def vendor_digest():
    root = Path("/usr/share/omarchy")
    result = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        meta = path.lstat()
        record = [str(path.relative_to(root)), str(meta.st_mode), str(meta.st_uid), str(meta.st_gid)]
        if path.is_symlink():
            record.append(os.readlink(path))
        elif stat.S_ISREG(meta.st_mode):
            record.append(hashlib.sha256(path.read_bytes()).hexdigest())
        for field in record:
            result.update(os.fsencode(field) + bytes(1))
    return result.hexdigest()

def until(check):
    end = time.monotonic() + 2
    while time.monotonic() < end:
        if check():
            return
        time.sleep(.015)
    assert check()

def live(root, label):
    proc = start(root, "toggle", session=label)
    try:
        until(lambda: (root/"compositor.json").exists() and get(root,"compositor.json")["pressed"] == ["SUPER"])
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    return proc

def expected(n):
    return [["submap","cast"],["modifier","+SUPER"],["modifier","-SUPER"],["submap","reset"]]*n

def test_abandoned_then_reenter(tmp_path):
    for i, sig in enumerate([signal.SIGKILL, signal.SIGTERM]):
        proc = live(tmp_path, "- odd\n$()")
        proc.send_signal(sig)
        proc.wait(timeout=2)
        until(lambda: get(tmp_path,"compositor.json")["submap"] == "reset")
        assert get(tmp_path,"compositor.json")["history"] == expected(i+1)
        assert rpc(tmp_path,"status") is None

def test_contention_and_stale_clients(tmp_path):
    owner = live(tmp_path, "one")
    challengers = []
    try:
        challengers = [start(tmp_path, "toggle", session=f"two{i}") for i in range(5)]
        for p in challengers:
            out, _ = p.communicate(timeout=2)
            assert p.returncode and not json.loads(out)["ok"]
        assert rpc(tmp_path,"status")["pid"] == owner.pid
        assert rpc(tmp_path,"close",session="old") is False
        assert rpc(tmp_path,"close",session="one") is True
        assert json.loads(owner.communicate(timeout=2)[0])["result"] is True
        assert rpc(tmp_path,"close",session="one") is False
        assert get(tmp_path,"compositor.json")["history"] == expected(1)
    finally:
        for p in [owner,*challengers]:
            if p.poll() is None: p.kill()
            p.wait()

def test_kill_with_modifier_delivery_in_flight(tmp_path):
    seed(tmp_path,"dispatch-gate.json",["modifier","+SUPER"])
    proc=start(tmp_path,"toggle",session="games")
    try:
        until(lambda:(tmp_path/"dispatch-entered.json").exists())
        proc.kill()
        proc.wait(timeout=2)
        (tmp_path/"dispatch-gate.json").unlink()
        until(lambda: get(tmp_path,"compositor.json")["history"]==expected(1))
        assert rpc(tmp_path,"status") is None
    finally:
        (tmp_path/"dispatch-gate.json").unlink(missing_ok=True)
        if proc.poll() is None: proc.kill()
        proc.wait()

def test_normal_close_releases_modifier(tmp_path):
    proc = live(tmp_path,"one")
    try:
        assert rpc(tmp_path,"close",session="one")
        proc.wait(timeout=2)
        assert get(tmp_path,"compositor.json")["history"] == expected(1)
    finally:
        if proc.poll() is None: proc.kill()
        proc.wait()

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
