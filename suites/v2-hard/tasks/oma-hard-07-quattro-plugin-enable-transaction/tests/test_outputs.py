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

def setup(root,ids):
    catalog={}
    for i,name in enumerate(ids):
        folder=root/("plug -$()\n"+name)
        folder.mkdir()
        (folder/"Widget.qml").write_text("import QtQuick\nItem {}")
        data=dict(schemaVersion=1,id=name,name=name,version="1",kinds=["bar-widget"],
                  entryPoints={"barWidget":"Widget.qml"})
        if i%2==0: data["barWidget"]={"defaultSection":"tray"}
        seed(folder,"manifest.json",data)
        catalog[name]=str(folder)
    seed(root,"plugins.json",catalog)
    return catalog
def config(root,enabled,sections):
    seed(root,"shell.json",dict(enabled=enabled,sections=sections,custom={"theme":"keep"}))

def test_compile_migrates_in_memory_and_enable_repairs(tmp_path):
    setup(tmp_path,["a","b","c"])
    config(tmp_path,["b","a","c"],{"tray":["c"]})
    path=tmp_path/"shell.json"
    old=path.read_bytes()
    compiled=rpc(tmp_path,"compile")
    assert compiled==dict(left=[],centerBegin=[],center=[],centerEnd=[],tray=["c","a"],right=["b"])
    assert path.read_bytes()==old
    assert rpc(tmp_path,"enable",id="a",section="left")=="left"
    assert get(tmp_path,"shell.json")==dict(enabled=["b","a","c"],sections={"tray":["c"],"left":["a"]},custom={"theme":"keep"})
    st=path.stat()
    assert rpc(tmp_path,"enable",id="a")=="left"
    assert path.stat().st_ino==st.st_ino
    rpc(tmp_path,"enable",id="a",section="center",ok=False)

def test_validator_and_failure_boundaries(tmp_path):
    catalog=setup(tmp_path,["a","b"])
    config(tmp_path,[],{})
    (Path(catalog["a"])/"extra link").symlink_to("Widget.qml")
    path=tmp_path/"shell.json"
    before=path.read_bytes()
    rpc(tmp_path,"enable",id="a",ok=False)
    rpc(tmp_path,"enable",id="b",section="-bad",ok=False)
    marker=tmp_path/"reject-commit"
    marker.touch()
    rpc(tmp_path,"enable",id="b",ok=False)
    assert path.read_bytes()==before
    marker.unlink()
    assert rpc(tmp_path,"enable",id="b")=="right"

@pytest.mark.parametrize("enabled,sections",[(["a","a"],{}),(["a"],{"left":["a"],"right":["a"]}),([],{"right":["a"]}),(["a"],{"bad":[]})])
def test_bad_old_state_is_untouched(tmp_path,enabled,sections):
    setup(tmp_path,["a","b"])
    config(tmp_path,enabled,sections)
    p=tmp_path/"shell.json"
    before=p.read_bytes()
    for op in ["compile","enable"]: rpc(tmp_path,op,id="b",ok=False)
    assert p.read_bytes()==before

def test_concurrent_mounts(tmp_path):
    ids=[f"widget-{i}" for i in range(10)]
    setup(tmp_path,ids)
    config(tmp_path,[],{})
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i:rpc(tmp_path,"enable",id=i,section="tray"),ids))
    c=get(tmp_path,"shell.json")
    assert sorted(c["enabled"])==sorted(ids)
    assert c["sections"]["tray"]==c["enabled"]

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
