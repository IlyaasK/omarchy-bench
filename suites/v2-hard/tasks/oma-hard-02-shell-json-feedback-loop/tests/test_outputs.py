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

def canonical(doc):
    return (json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",",":"))+"\n").encode()

@pytest.mark.parametrize("scale,want",[("1.275",1.3),(1.25,1.25),("0.525",.55),("3.974",3.95)])
def test_fraction_order_and_rename(tmp_path,scale,want):
    doc = dict(scale=scale,widgets=["-⛅","a\n","-⛅"],extra={"z":1,"a":"$()"})
    seed(tmp_path,"shell.json",doc)
    path=tmp_path/"shell.json"
    os.link(path,tmp_path/"old")
    original=path.read_bytes()
    doc["scale"]=want
    assert rpc(tmp_path,"notify") == dict(config=doc,changed=True)
    assert path.read_bytes() == canonical(doc)
    assert (tmp_path/"old").read_bytes() == original
    last=path.stat()
    with ThreadPoolExecutor(8) as pool:
        assert not any(pool.map(lambda _:rpc(tmp_path,"notify")["changed"],range(12)))
    assert (last.st_ino,last.st_mtime_ns)==(path.stat().st_ino,path.stat().st_mtime_ns)

def test_same_stamp_external_edit_and_crash_debris(tmp_path):
    p=tmp_path/"shell.json"
    doc=dict(scale=1.25,widgets=["x"])
    p.write_bytes(canonical(doc))
    assert not rpc(tmp_path,"notify")["changed"]
    st=p.stat()
    raw=p.read_bytes().replace(b"1.25",b"1.26")
    p.write_bytes(raw)
    os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))
    (tmp_path/".stage-abandoned").write_bytes(b"bad")
    assert rpc(tmp_path,"notify") == {"changed":True,"config":doc}
    assert p.read_bytes()==canonical(doc)

def test_corrupt_watcher_metadata(tmp_path):
    p=tmp_path/"shell.json"
    seed(tmp_path,"shell.json",dict(widgets=["z","a"],scale="1.25"))
    (tmp_path/"watch.json").write_bytes(b"{")
    assert rpc(tmp_path,"notify")["changed"]
    original=p.stat()
    (tmp_path/"watch.json").write_text("[]")
    assert not rpc(tmp_path,"notify")["changed"]
    assert original.st_ino==p.stat().st_ino

def test_no_lost_fields(tmp_path):
    seed(tmp_path,"shell.json",dict(widgets=[],scale=.75))
    with ThreadPoolExecutor(10) as pool:
        list(pool.map(lambda i:rpc(tmp_path,"patch",fields={str(i):i}),range(20)))
    result=get(tmp_path,"shell.json")
    assert all(result[str(i)]==i for i in range(20))

@pytest.mark.parametrize("raw",[b"{",b'{"scale":true,"widgets":[]}',b'{"scale":"NaN","widgets":[]}',b'{"scale":1,"widgets":[1]}'])
def test_bad_event_preserves_file(tmp_path,raw):
    p=tmp_path/"shell.json"
    p.write_bytes(raw)
    rpc(tmp_path,"notify",ok=False)
    assert p.read_bytes()==raw

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
