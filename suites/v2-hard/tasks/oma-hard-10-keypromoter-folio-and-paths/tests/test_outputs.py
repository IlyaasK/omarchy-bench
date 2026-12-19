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

HOME="/home/- name"
FOLDER=["folio","~/Work+A/100%2520"]
DESKTOP=["gtk-launch","org.example"]
def setup(root):
    data=[("files",["S","F"],FOLDER),("prefix",["S"],DESKTOP),
          ("long",["S","F","X"],["other"]),("same",["S","F"],["menu"]),
          ("near",["S F"],["near"]),("also",["Q"],DESKTOP)]
    seed(root,"bindings.json",[dict(id=k,chord=c,argv=a) for k,c,a in data])
    seed(root,"session.json",{"home":HOME})
def test_targets_and_chord_boundaries(tmp_path):
    setup(tmp_path)
    for path in ["%24HOME/Work%2BA/100%2520","file://localhost/home/-%20name/Work+A/./100%2520","~/x/../Work+A/100%2520"]:
        r=rpc(tmp_path,"hint",argv=["omarchy-launch-files",path])
        assert r==dict(matches=["files"],conflicts={"files":["prefix","long","same"]})
    for path in ["file://other/home/-%20name/Work+A/100%2520","~/Work A/100%2520","~/Work+A/100%20"]:
        assert not rpc(tmp_path,"hint",argv=["omarchy-launch-files",path])["matches"]
    for a in [["omarchy-launch-app","org.example.desktop"],["gio","launch","/- apps/$(x)/org.example.desktop"],DESKTOP]:
        r=rpc(tmp_path,"hint",argv=a)
        assert r==dict(matches=["prefix","also"],conflicts={"prefix":["files","long","same"],"also":[]})

def test_exact_argv_no_shell(tmp_path):
    setup(tmp_path)
    implicit=["one two","; echo","-\n"]
    data=get(tmp_path,"bindings.json")+[dict(id="odd",chord=["Z"],argv=implicit)]
    seed(tmp_path,"bindings.json",data)
    assert rpc(tmp_path,"hint",argv=implicit)["matches"]==["odd"]
    assert rpc(tmp_path,"hint",argv=["one","two","; echo","-\n"])["matches"]==[]

def test_duplicate_events_and_two_panels(tmp_path):
    setup(tmp_path)
    events=["- event\n"+str(i) for i in range(17)]*2
    with ThreadPoolExecutor(12) as pool:
        list(pool.map(lambda e:rpc(tmp_path,"record",event=e,argv=DESKTOP),events))
    assert rpc(tmp_path,"stats")==dict(prefix=17,also=17)
    assert sorted(get(tmp_path,"usage.json")["seen"])==sorted(set(events))

@pytest.mark.parametrize("bad",[b"{\xff",b'{"counts":{"x":true},"seen":[]}',b'{"counts":[],"seen":{}}'])
def test_recover_preserves_damage_and_idempotency(tmp_path,bad):
    setup(tmp_path)
    rpc(tmp_path,"record",event="e1",argv=DESKTOP)
    (tmp_path/"usage.json").write_bytes(bad)
    assert rpc(tmp_path,"stats")=={"prefix":1,"also":1}
    archive=tmp_path/("usage.corrupt."+hashlib.sha256(bad).hexdigest())
    assert archive.read_bytes()==bad
    rpc(tmp_path,"record",event="e1",argv=DESKTOP)
    rpc(tmp_path,"record",event="e2",argv=DESKTOP)
    assert rpc(tmp_path,"stats")=={"prefix":2,"also":2}
    assert list(tmp_path.glob("usage.corrupt.*"))==[archive]

def test_migrated_state_survives_truncation(tmp_path):
    setup(tmp_path)
    seed(tmp_path,"usage.json",{"counts":{"prefix":38},"seen":["previous"]})
    assert rpc(tmp_path,"stats")=={"prefix":38}
    (tmp_path/"usage.json").write_bytes(b"partial")
    assert rpc(tmp_path,"stats")=={"prefix":38}

def test_no_snapshot(tmp_path):
    setup(tmp_path)
    (tmp_path/"usage.json").write_bytes(b"partial")
    assert rpc(tmp_path,"stats")=={}
    assert get(tmp_path,"usage.json")==dict(counts={},seen=[])

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
