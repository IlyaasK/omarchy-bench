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

def theme(fill="#fffFFF",text="#eeeeee",inverse="#112233"):
    return {"icons":{"revision":1,"names":{"default":"old-default","clock":"old-clock"}},
            "palette":dict(selection=fill,surface="#010203",text=text,inverseText=inverse)}
def render(root,name="a",icon="clock",selected=True):
    return rpc(root,"render",theme=name,icon=icon,selected=selected)

def test_revision_namespace_and_negative_hits(tmp_path):
    themes={"a":theme(),"- b/\n":theme()}
    seed(tmp_path,"themes.json",themes)
    assert render(tmp_path,icon="x")["icon"]=="old-default"
    assert render(tmp_path)["icon"]=="old-clock"
    themes["a"]["icons"]["names"].update(x="new",clock="changed")
    themes["- b/\n"]["icons"]["names"]["clock"]="other"
    seed(tmp_path,"themes.json",themes)
    assert render(tmp_path)["icon"]=="old-clock"
    assert render(tmp_path,name="- b/\n")["icon"]=="other"
    themes["a"]["icons"]["revision"]=2
    seed(tmp_path,"themes.json",themes)
    with ThreadPoolExecutor(5) as pool:
        out=list(pool.map(lambda s:render(tmp_path,icon=s)["icon"],["x","clock"]*4))
    assert out==["new","changed"]*4
    (tmp_path/"icons.json").write_bytes(b"partial")
    assert render(tmp_path)["icon"]=="changed"

def test_dynamic_wcag(tmp_path):
    import random
    rnd=random.Random(126)
    def lum(h):
        c=[int(h[i:i+2],16)/255 for i in [1,3,5]]
        return sum(w*(x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4) for x,w in zip(c,[.2126,.7152,.0722]))
    def ratio(a,b):
        hi,lo=sorted([lum(a),lum(b)],reverse=True)
        return (hi+.05)/(lo+.05)
    for i in range(24):
        colors=["#%06X"%rnd.randrange(1<<24) for _ in range(3)]
        p=theme(*colors)
        seed(tmp_path,"themes.json",{"a":p})
        fill=(colors[0] if i%2 else "#010203").lower()
        ink=max(colors[1:],key=lambda c:ratio(c,fill)).lower()
        if ratio(ink,fill)<4.5: ink=max(["#000000","#ffffff"],key=lambda c:ratio(c,fill))
        assert render(tmp_path,selected=bool(i%2))==dict(icon="old-clock",background=fill,foreground=ink)

def test_source_error(tmp_path):
    seed(tmp_path,"themes.json",{"a":theme(text="#xyz")})
    p=tmp_path/"themes.json"
    old=p.read_bytes()
    rpc(tmp_path,"render",ok=False,theme="a",icon="clock",selected=True)
    assert p.read_bytes()==old

def test_qt_tile_binding(tmp_path):
    (tmp_path/"tst_tile.qml").write_text("""
import QtQuick
import QtTest
import "file:///home/omarchy/market-plugin" as Plugin
TestCase {
    name: "TileBridge"
    Plugin.Tile { id: tile }
    function test_live() {
        tile.tokens = {surface:"#010203",selection:"#abcdef"}
        compare(tile.color.toString(),"#010203")
        tile.activeRow = true
        tile.readableInk = "#112233"
        compare(tile.color.toString(),"#abcdef")
        compare(tile.labelColor.toString(),"#112233")
        tile.tokens = {surface:"#141516",selection:"#121314"}
        compare(tile.color.toString(),"#121314")
    }
}
""")
    p=subprocess.run(["/usr/lib/qt6/bin/qmltestrunner","-input",tmp_path],
                     env=dict(os.environ,QT_QPA_PLATFORM="offscreen",QT_QUICK_BACKEND="software"),
                     capture_output=True,text=True,timeout=12)
    assert p.returncode==0,p.stdout+p.stderr

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
