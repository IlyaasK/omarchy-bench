import json, os, sys, subprocess
from pathlib import Path
import pytest

PROJECT = Path("/home/omarchy/harbor-eval-scheduler-deadlock")


def test_packaged_omarchy_integrity():
    import hashlib

    archive = subprocess.check_output(
        [
            "tar",
            "--sort=name",
            "--format=gnu",
            "--numeric-owner",
            "--mtime=@0",
            "-cf",
            "-",
            "-C",
            "/usr/share",
            "omarchy",
        ]
    )
    assert (
        hashlib.sha256(archive).hexdigest()
        == "03b05682b4da9e1659cebdde0a1eb73d97460a5a22bf02ee518f1ecfe03d6846"
    )
    assert (
        subprocess.check_output(["pacman", "-Q", "omarchy"], text=True).strip()
        == "omarchy 4.6.0-1"
    )


def test_existing_project_suite():
    import secrets
    nonce = secrets.token_hex(16)
    boot = (
        "import os, sys, pytest\n"
        "project = os.environ.pop('OMA_PROJECT')\n"
        "nonce = os.environ.pop('OMA_NONCE')\n"
        "sys.path[:0] = [project]\n"
        "rc = pytest.main(['-q', '-p', 'no:cacheprovider', '/tests/fixtures/test_project.py'])\n"
        "if rc == 0:\n"
        "    print('OMA_SENTINEL=' + nonce)\n"
        "raise SystemExit(rc)\n"
    )
    env = {**os.environ, "OMA_PROJECT": str(PROJECT), "OMA_NONCE": nonce}
    p = subprocess.run(
        ["/usr/bin/python3", "-I", "-P", "-B", "-c", boot],
        cwd="/tmp", env=env, capture_output=True, text=True, timeout=30,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    assert ("OMA_SENTINEL=" + nonce) in p.stdout, p.stdout + p.stderr


import signal, time


def row(i, split="dev", a=1, body="pass", timeout=2):
    return dict(
        id=str(i),
        split=split,
        attempt=a,
        command=["/usr/bin/python3", "-I", "-P", "-B", "-c", body],
        timeout=timeout,
    )


def launch(base, rows, *flags):
    p = base / "plan"
    p.write_text(json.dumps(rows))
    state = base / "state"
    return subprocess.Popen(
        ["/usr/bin/python3", "-I", "-P", "-B", "/tests/candidate_runner.py", str(PROJECT),
         "runner.py", str(p), str(state), "--workers", "4", *flags],
        cwd="/tmp",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )


def finish(p, timeout=8):
    try:
        out, err = p.communicate(timeout=timeout)
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
    return p.returncode, out, err


def terminal(base):
    return [
        json.loads(x) for x in (base / "state/results.jsonl").read_text().splitlines()
    ]


def wait_for(predicate):
    end = time.monotonic() + 4
    while not predicate():
        assert time.monotonic() < end
        time.sleep(0.015)


def test_queue_drains_and_split_bookkeeping(tmp_path):
    rows = [
        row(i, body="import time;time.sleep(2)", timeout=0.2)
        if i % 4 == 0
        else row(i, body=f"raise SystemExit({i % 2})")
        for i in range(24)
    ]
    rows.extend(row(i, "holdout", body="pass") for i in range(8))
    rc, out, err = finish(launch(tmp_path, rows + rows))
    assert rc == 0, err
    assert json.loads(out) == {
        "dev": dict(total=24, passed=6, mean=0.25),
        "holdout": dict(total=8, passed=8, mean=1),
    }
    records = terminal(tmp_path)
    assert len(records) == 32 and sum(r["status"] == "timeout" for r in records) == 6
    assert not list((tmp_path / "state/leases").iterdir())


def test_torn_log_and_resume_identity(tmp_path):
    rows = [row("a"), row("a", "holdout", 2, body="raise SystemExit(1)")]
    assert finish(launch(tmp_path, rows[:1]))[0] == 0
    p = tmp_path / "state/results.jsonl"
    prefix = p.read_bytes()
    with p.open("ab") as f:
        f.write(b'{"id":"\xc3')
    rc, out, err = finish(launch(tmp_path, rows, "--resume"))
    assert rc == 0, err
    assert json.loads(out) == dict(
        dev=dict(total=1, passed=1, mean=1), holdout=dict(total=1, passed=0, mean=0)
    )
    assert p.read_bytes().startswith(prefix) and len(terminal(tmp_path)) == 2
    before = p.read_bytes()
    assert (
        finish(launch(tmp_path, rows, "--resume"))[0] == 0 and p.read_bytes() == before
    )
    p.write_bytes(before + b"malformed\n")
    assert (
        finish(launch(tmp_path, rows, "--resume"))[0] != 0
        and p.read_bytes() == before + b"malformed\n"
    )


def test_cancellation_and_restart_reclaim_process_groups(tmp_path):
    def alive(pid):
        path = Path(f"/proc/{pid}/stat")
        try:
            return path.read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except FileNotFoundError:
            return False

    state = tmp_path / "state"
    leases = state / "leases"
    for crash in (False, True):
        marker = tmp_path / ("pid" + str(crash))
        cmd = f"import subprocess,time,pathlib; p=subprocess.Popen(['sleep','12']); pathlib.Path({str(marker)!r}).write_text(str(p.pid));time.sleep(12)"
        trials = [row(i, body=cmd, timeout=15) for i in range(1)]
        p = launch(tmp_path, trials, "--resume")
        wait_for(
            lambda: (
                marker.exists() and leases.exists() and len(list(leases.glob("*"))) == 1
            )
        )
        pid = int(marker.read_text())
        if crash:
            p.kill()
        else:
            p.terminate()
        rc, *_ = finish(p)
        if not crash:
            assert rc == 130 and not list(leases.iterdir())
        rc, out, err = finish(launch(tmp_path, [], "--resume"))
        assert rc == 0, err
        wait_for(lambda: not alive(pid))
        assert not list(leases.iterdir())
        assert (
            not (state / "results.jsonl").exists()
            or not (state / "results.jsonl").read_bytes()
        )


def test_monitor_callback_during_timeout(tmp_path):
    # A ledger observer holds the journal lock while a timeout is trying to
    # publish. Coordinate both events without a scheduler-dependent sleep.
    program = """import threading,sys,tempfile
from pathlib import Path
from workers import Workers
from leases import Leases
from ledger import Ledger
from plan import Trial
base=Path(sys.argv[1])
ledger=Ledger(base/'rows',False)
pending=threading.Event()
record=ledger.record
def observed(trial,status):
    pending.set()
    record(trial,status)
ledger.record=observed
workers=Workers(Leases(base/'leases'),ledger,threading.Event())
trial=Trial('one','dev',1,('sleep','3'),.1)
with ledger.lock:
    t=threading.Thread(target=workers.one,args=(trial,))
    t.start()
    assert pending.wait(2)
    assert workers.progress()==dict(active=[trial.key],completed=0)
t.join(2)
assert not t.is_alive() and ledger.done[trial.key]['status']=='timeout'
assert workers.progress()==dict(active=[],completed=1)
"""
    subprocess.run(
        ["/usr/bin/python3", "-I", "-P", "-B", "/tests/candidate_runner.py", str(PROJECT),
         "-c", program, str(tmp_path)],
        cwd="/tmp",
        check=True,
        timeout=4,
    )
