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

def device(root,addr,vendor="0x10de",kind="0x030200",status="active",sample="31.5"):
    node=root/"sys/bus/pci/devices"/addr
    (node/"power").mkdir(parents=True,exist_ok=True)
    for k,v in [("vendor",vendor),("class",kind),("power/runtime_status",status),("sample",sample)]:
        if v is not None: (node/k).write_text(v+"\n")
    return node

def calls(root):
    return get(root,"calls.json") if (root/"calls.json").exists() else []

def test_suspended_and_sibling_functions(tmp_path):
    a="0000:01:00.0"
    device(tmp_path,a,status="suspended")
    device(tmp_path,"0000:01:00.1",kind="0x040300")
    device(tmp_path,"0000:02:00.0",vendor="0x1002")
    device(tmp_path,"0000:03:00.0",status=None)
    r=rpc(tmp_path,"poll",now=0)
    assert r=={k:dict(state="idle",watts=None) for k in [a,"0000:03:00.0"]}
    assert calls(tmp_path)==[]

def test_hysteresis_failed_attempts_and_duplicate_polls(tmp_path):
    a="0000:07:00.0"
    node=device(tmp_path,a)
    def poll(t): return rpc(tmp_path,"poll",now=t)[a]
    assert poll(0)==poll(199)==dict(state="warming",watts=None)
    with ThreadPoolExecutor(8) as pool:
        rows=list(pool.map(poll,[200]*12))
    assert rows==[dict(state="active",watts=31.5)]*12 and calls(tmp_path)==[a]
    (node/"sample").write_text("NaN")
    for t in (1199,1200,1201): assert poll(t)["watts"]==31.5
    assert calls(tmp_path)==[a,a]
    (node/"power/runtime_status").write_text("suspending")
    assert poll(1202)==dict(state="idle",watts=31.5)
    (node/"power/runtime_status").write_text("active")
    (node/"sample").write_text("9")
    assert poll(1900)["state"]=="warming"
    assert poll(2100)==dict(state="active",watts=9)
    assert calls(tmp_path)==[a]*3

def test_independent_lifetimes_and_detach(tmp_path):
    import shutil
    a,b="0000:01:00.0","0000:06:00.0"
    node=device(tmp_path,a,sample="4",status="suspended")
    device(tmp_path,b,sample="12")
    rpc(tmp_path,"poll",now=0)
    (node/"power/runtime_status").write_text("active")
    assert rpc(tmp_path,"poll",now=200)=={a:dict(watts=None,state="warming"),b:dict(watts=12,state="active")}
    assert {k:v["watts"] for k,v in rpc(tmp_path,"poll",now=400).items()}=={a:4,b:12}
    shutil.rmtree(node)
    assert list(rpc(tmp_path,"poll",now=500))==[b]
    device(tmp_path,a,status="suspended")
    assert rpc(tmp_path,"poll",now=501)[a]==dict(state="idle",watts=None)

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
