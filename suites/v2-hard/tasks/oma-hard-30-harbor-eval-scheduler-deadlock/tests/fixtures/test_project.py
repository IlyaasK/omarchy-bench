from plan import read
from ledger import Ledger
from leases import Leases
import json


def test_empty_summary(tmp_path):
    l = Ledger(tmp_path / "l", False)
    assert l.summary({}) == {
        k: dict(total=0, passed=0, mean=0) for k in ("dev", "holdout")
    }


def test_duplicate_in_plan(tmp_path):
    p = tmp_path / "plan"
    t = dict(id="stub", attempt=1, split="dev", command=["true"], timeout=1)
    p.write_text(json.dumps([t, t]))
    assert len(read(p)) == 1


def test_recover_empty(tmp_path):
    leases = Leases(tmp_path / "leases")
    leases.recover()
    assert not list(leases.path.iterdir())


from report import counts


def test_report_ignores_torn_suffix(tmp_path):
    p = tmp_path / "results"
    r = dict(id="t", attempt=1, split="holdout", status="pass", reward=1)
    p.write_bytes((json.dumps(r) + "\n").encode() + b"{")
    assert counts(p, "dev") == {"pass": 0, "fail": 0, "timeout": 0}
    assert p.read_bytes().endswith(b"{")
