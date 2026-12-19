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

def preview(root,c="tui",p="wide",ttl=3000):
    return rpc(root,"preview",client=c,profile=p,ttl_ms=ttl)

def test_cross_client_and_stale_dialog(tmp_path):
    token=preview(tmp_path)
    assert rpc(tmp_path,"status",client="panel")==dict(pending=True,profile="wide",token=None)
    assert rpc(tmp_path,"status",client="tui")["token"]==token
    for client,t in [("panel",token),("tui","old")]:
        assert not rpc(tmp_path,"keep",client=client,token=t)
    assert rpc(tmp_path,"keep",client="tui",token=token)
    new=preview(tmp_path,p="- 4k\n$()")
    assert new!=token and not rpc(tmp_path,"cancel",client="tui",token=token)
    assert rpc(tmp_path,"cancel",client="tui",token=new)
    assert get(tmp_path,"display.json")["profile"]=="wide"

def test_cancelled_timer_and_orphan_timeout(tmp_path):
    seed(tmp_path,"display.json",{"profile":"base","transform":3})
    token=preview(tmp_path,ttl=700)
    assert rpc(tmp_path,"cancel",client="tui",token=token)
    preview(tmp_path,c="panel",ttl=1700)
    time.sleep(.8)
    assert get(tmp_path,"display.json")["profile"]=="wide"
    deadline=time.monotonic()+1.4
    while time.monotonic()<deadline and get(tmp_path,"display.json")["profile"]!="base":
        time.sleep(.02)
    assert get(tmp_path,"display.json")=={"profile":"base","transform":3}

def test_only_one_preview_wins(tmp_path):
    procs=[start(tmp_path,"preview",client=str(i),profile=str(i),ttl_ms=3000) for i in range(10)]
    replies=[json.loads(p.communicate(timeout=4)[0]) for p in procs]
    assert sum(x["ok"] for x in replies)==1

def test_measure(tmp_path):
    for h,rows in [(0,3),(29,10),(105,7),(460,3),(300,0)]:
        height=min(h,44+32*rows)
        assert rpc(tmp_path,"layout",available=h,rows=rows)==dict(height=height,body=max(0,height-44),footer=min(44,height))

def test_offscreen_resize(tmp_path):
    (tmp_path/"tst_panel.qml").write_text("""
import QtQuick
import QtTest
import "file:///home/omarchy/market-plugin" as Plugin
TestCase {
    name: "Compact"
    Plugin.CompactPanel { id: panel }
    function test_resize() {
        panel.rowCount = 8
        for (const h of [600, 101, 19, 0, 71, 600]) {
            panel.availableHeight = h
            let expected = Math.min(300,h)
            compare(panel.height, expected)
            compare(panel.footerHeight, Math.min(expected,44))
            compare(panel.bodyHeight, Math.max(0,expected-44))
        }
    }
}
""")
    p=subprocess.run(["/usr/lib/qt6/bin/qmltestrunner","-input",tmp_path],
                     env=dict(os.environ,QT_QPA_PLATFORM="offscreen",QT_QUICK_BACKEND="software"),
                     capture_output=True,text=True,timeout=12)
    assert p.returncode==0 and "Binding loop" not in p.stderr,p.stdout+p.stderr

def test_vendor_tree():
    assert vendor_digest() == '98db4fe8a5d29b2dc3f0ba53783f739108166ffb11da57145b77e6626ea7e8f8'
