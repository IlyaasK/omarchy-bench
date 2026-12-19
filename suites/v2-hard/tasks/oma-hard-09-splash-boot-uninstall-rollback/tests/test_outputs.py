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

PATHS=("splash/theme.conf","lock/theme.conf","limine/drop-ins/90-lock.conf","limine/entries/lock.conf")
HEAD=b"# lock-explorer\n"
def raw(root,name,data):
    p=root/name
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_bytes(data)
def snap(root):
    names=(*PATHS,"install.json","plymouth/theme.conf","plymouth/lock-explorer.conf","limine/drop-ins/other")
    return {n:(root/n).read_bytes() for n in names if (root/n).exists()}
def payload(theme):
    return HEAD+json.dumps(dict(theme=theme),ensure_ascii=False,separators=(",",":")).encode()+b"\n"

def test_legacy_and_multiple_updates(tmp_path):
    raw(tmp_path,PATHS[0],b"\x00previous\xff")
    raw(tmp_path,PATHS[3],HEAD+b"original user backup")
    raw(tmp_path,"limine/drop-ins/other",b"keep")
    raw(tmp_path,"plymouth/theme.conf",b"system")
    before=snap(tmp_path)
    for name in ["- light\n$()","北"]:
        assert rpc(tmp_path,"apply",theme=name)==name
        assert all((tmp_path/p).read_bytes()==payload(name) for p in PATHS)
    assert rpc(tmp_path,"uninstall")
    assert snap(tmp_path)==before
    assert rpc(tmp_path,"uninstall")
    assert snap(tmp_path)==before

@pytest.mark.parametrize("op",["apply","uninstall"])
def test_cut_at_each_boundary_recovers_previous_commit(tmp_path,op):
    rpc(tmp_path,"apply",theme="base")
    before=snap(tmp_path)
    for index in range(1,5):
        proc=start(tmp_path,op,theme="changed",cut_after=index)
        proc.communicate(timeout=5)
        assert proc.returncode==73
        assert rpc(tmp_path,"status")=="base"
        assert snap(tmp_path)==before
        assert rpc(tmp_path,"status")=="base"

def test_first_install_crash_and_orphan_sweep(tmp_path):
    raw(tmp_path,PATHS[0],b"foreign")
    raw(tmp_path,PATHS[2],HEAD+b"abandoned")
    raw(tmp_path,PATHS[3],b"# lock-explorer extra\n")
    raw(tmp_path,"plymouth/lock-explorer.conf",HEAD+b"abandoned")
    before=snap(tmp_path)
    p=start(tmp_path,"apply",theme="x",cut_after=3)
    p.wait(timeout=5)
    assert p.returncode==73 and rpc(tmp_path,"status") is None
    assert snap(tmp_path)==before
    for _ in range(2): rpc(tmp_path,"uninstall")
    assert snap(tmp_path)=={PATHS[0]:b"foreign",PATHS[3]:b"# lock-explorer extra\n"}

def test_parallel_updates_restore_once(tmp_path):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i:rpc(tmp_path,"apply",theme=str(i)),range(10)))
    name=rpc(tmp_path,"status")
    assert all((tmp_path/p).read_bytes()==payload(name) for p in PATHS)
    rpc(tmp_path,"uninstall")
    assert snap(tmp_path)=={}

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
