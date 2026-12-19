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

def workspace(n,*items):
    return dict(seq=n,kind="workspaces",items=list(items))

def monitor(n,name,connected,modes,pref=None):
    return dict(seq=n,kind="monitor",name=name,connected=connected,modes=modes,preferred=pref)

def test_workspace_identity_and_duplicate(tmp_path):
    e=workspace(1, {"id":2},{"id":-3,"name":"special:x y"},{"name":"special:qconsole"},
                {"id":2},{"id":False},{},{"name":"special:x y"})
    r=rpc(tmp_path,"apply",events=[e])
    assert r["workspaces"]==["2","special:x y","special:qconsole"]
    assert rpc(tmp_path,"apply",events=[workspace(1)])==r

def test_transient_fallback_is_not_preference(tmp_path):
    laptop="eDP-1"
    dock="- Dock\n$()"
    events=[monitor(1,laptop,True,["native","wide"],"native"),monitor(2,dock,True,["wide"],"wide"),
            monitor(3,laptop,False,[]),monitor(4,laptop,True,["800x600"],"800x600"),
            monitor(5,laptop,True,["800x600","wide","native"]),
            monitor(6,laptop,True,["800x600","wide"],"missing")]
    for event,expected in zip(events,["native","native",None,"800x600","native","wide"]):
        view=rpc(tmp_path,"apply",events=[event])
        assert view["outputs"][laptop]==expected
    assert view["outputs"][dock]=="wide"

def test_gaps_concurrent_replay_and_snapshot_repair(tmp_path):
    assert rpc(tmp_path,"apply",events=[workspace(13,{"id":13})])["seq"]==0
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n:rpc(tmp_path,"apply",events=[workspace(n,{"id":n})]),range(12,0,-1)))
    rpc(tmp_path,"apply",events=[workspace(13,{"id":99})])
    for garbage in [b"{",b'{"seq":2}',None]:
        p=tmp_path/"view.json"
        if garbage is None: p.unlink(missing_ok=True)
        else: p.write_bytes(garbage)
        assert rpc(tmp_path,"view")==dict(seq=13,workspaces=["13"],outputs={})

def test_bad_batch_is_atomic(tmp_path):
    rpc(tmp_path,"apply",events=[workspace(1)])
    before=(tmp_path/"events.json").read_bytes()
    rpc(tmp_path,"apply",ok=False,events=[workspace(2),dict(seq=3,kind="garbage")])
    assert (tmp_path/"events.json").read_bytes()==before

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
