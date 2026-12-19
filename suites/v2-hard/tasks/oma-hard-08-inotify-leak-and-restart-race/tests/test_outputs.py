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

def invoke(root,op,now): return rpc(root,op,now=now)
def install(root):
    names=["- slow\n$()"]+[f"plug {i}" for i in range(16)]
    delays=dict(zip(names,[300,*range(0,160,10)]))
    seed(root,"plugins.json",delays)
    return delays

def test_burst_and_readiness(tmp_path):
    delays=install(tmp_path)
    (tmp_path/"ready.lock").write_text("99")
    for t in (0,15,44): assert invoke(tmp_path,"reload",t)["phase"]=="queued"
    assert not (tmp_path/"ready.lock").exists()
    assert invoke(tmp_path,"tick",93)["generation"]==0
    assert invoke(tmp_path,"tick",94)==dict(generation=1,phase="booting",ready=["plug 0"])
    seed(tmp_path,"plugins.json",{})
    for t in (132,244,393,394):
        ready=[n for n,d in delays.items() if t>=94+d]
        assert invoke(tmp_path,"tick",t)==dict(generation=1,phase="ready" if t==394 else "booting",ready=ready)
        assert (tmp_path/"ready.lock").exists()==(t==394)
    assert (tmp_path/"ready.lock").read_text()=="1"
    (tmp_path/"ready.lock").write_text("other")
    invoke(tmp_path,"tick",395)
    assert (tmp_path/"ready.lock").read_text()=="1"

def test_leak_budget_orphan_groups_and_retries(tmp_path):
    delays=install(tmp_path)
    foreign={"owner":"backup","role":"wrapper","group":"x","fds":2}
    orphan={"owner":"shell","role":"reader","group":"old","fds":2,"plugin":"gone"}
    seed(tmp_path,"processes.json",[foreign,orphan])
    seed(tmp_path,"capacity.json",2+3*len(delays))
    for step in range(3):
        t=step*100
        invoke(tmp_path,"reload",t)
        with ThreadPoolExecutor(5) as pool:
            results=list(pool.map(lambda _:invoke(tmp_path,"tick",t+50),range(7)))
        assert all(r["generation"]==step+1 for r in results)
        rows=get(tmp_path,"processes.json")
        assert foreign in rows and orphan not in rows
        shell=[row for row in rows if row["owner"]=="shell"]
        assert len(shell)==2*len(delays)
        assert len({r["group"] for r in shell})==len(delays)
        for name in delays:
            pair=[r for r in shell if r["plugin"]==name]
            assert len({r["group"] for r in pair})==1
            assert sorted((r["role"],r["fds"]) for r in pair)==[("reader",2),("wrapper",1)]
    seed(tmp_path,"capacity.json",3)
    invoke(tmp_path,"reload",300)
    rpc(tmp_path,"tick",now=350,ok=False)
    assert get(tmp_path,"processes.json")==rows
    seed(tmp_path,"capacity.json",200)
    assert invoke(tmp_path,"tick",360)["generation"]==4

def test_failed_expansion_does_not_publish(tmp_path):
    seed(tmp_path,"plugins.json",{"a":0})
    invoke(tmp_path,"reload",0)
    invoke(tmp_path,"tick",50)
    before=get(tmp_path,"processes.json")
    seed(tmp_path,"plugins.json",{"b":10,"c":15})
    seed(tmp_path,"capacity.json",5)
    invoke(tmp_path,"reload",60)
    rpc(tmp_path,"tick",now=110,ok=False)
    assert get(tmp_path,"processes.json")==before
    assert not (tmp_path/"ready.lock").exists()

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
