import json
import os
from pathlib import Path
import subprocess

import pytest

PROJECT = Path("/home/omarchy/snap-pac")


@pytest.fixture
def transaction(tmp_path):
    hooks = Path("/etc/snap-pac")
    hooks.mkdir(exist_ok=True)
    Path("/etc/conf.d").mkdir(exist_ok=True)
    Path("/etc/snap-pac.conf").write_text('ABORT_ON_FAIL=yes\nDESC_LIMIT=256\n')
    log = tmp_path / "snapshots"
    shim = tmp_path / "snapper"
    shim.write_text("""#!/usr/bin/python
import json, os, sys
args = sys.argv[1:]
def get(k):
    return args[args.index(k)+1] if k in args else None
cfg=get('--config')
with open(os.environ['SNAPLOG'],'a') as f:
    print(json.dumps([cfg, get('--type'), get('--description'), get('--cleanup-algorithm'), get('--pre-number')]), file=f)
print(100 + sum(cfg.encode()))
""")
    shim.chmod(0o755)
    def run(order, configs):
        Path("/etc/conf.d/snapper").write_text(f'SNAPPER_CONFIGS="{" ".join(order)}"\n')
        for name in order:
            cfg = hooks / f"{name}.conf"
            cfg.unlink(missing_ok=True)
            Path(f"/tmp/snap-pac-pre_{name}").unlink(missing_ok=True)
            if name in configs:
                cfg.write_text(configs[name])
        for phase in ("pre","post"):
            subprocess.run(["bash", "scripts/snap-pac", phase], cwd=PROJECT, check=True, capture_output=True,
                     text=True, timeout=8, env={**os.environ,"PATH":f"{tmp_path}:{os.environ['PATH']}","SNAPLOG":str(log)})
        assert not any(Path(f"/tmp/snap-pac-pre_{name}").exists() for name in order)
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return run


custom = 'PRE_POST=yes\nPRE_DESCRIPTION="before photos"\nPOST_DESCRIPTION="after photos"\nCLEANUP_ALGORITHM=timeline\n'


@pytest.mark.parametrize("order", [
    ["root","home","scratch"], ["home","scratch","root"], ["scratch","home","root"],
])
def test_per_configuration_pairs(transaction, order):
    records = transaction(order, {"home":custom})
    enabled = [n for n in order if n in ("root","home")]
    assert [(n,p) for n,p,*_ in records] == [(n,p) for p in ("pre","post") for n in enabled]
    for name,phase,description,cleanup,pre in records:
        if name == "home":
            assert description == ("before photos" if phase == "pre" else "after photos")
            assert cleanup == "timeline"
        else:
            assert description and description not in {"before photos","after photos"}
            assert cleanup == "number"
        assert pre == (str(100 + sum(name.encode())) if phase == "post" else None)


def test_partial_config_does_not_inherit_missing_fields(transaction):
    records = transaction(["home","data","root"], {
        "home":custom, "data":'PRE_POST=yes\nPOST_DESCRIPTION="finished data"\n', "root":"PRE_POST=no\n"})
    assert [(r[0],r[1]) for r in records] == [("home","pre"),("data","pre"),("home","post"),("data","post")]
    assert records[1][2] and records[1][2] != "before photos"
    assert records[1][3] == records[3][3] == "number"
    assert records[3][2] == "finished data"
