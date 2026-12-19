import fnmatch
import os
from pathlib import Path
import subprocess

import pytest

PROJECT = Path("/home/omarchy/mkinitcpio")


def targets_for(paths):
    # Replay an ALPM Path/Upgrade transaction. NeedsTargets delivers only matching paths.
    text = (PROJECT / "libalpm/hooks/90-mkinitcpio-install.hook").read_text()
    patterns = []
    for block in text.split("[Trigger]")[1:]:
        fields = {}
        for line in block.split("[Action]")[0].splitlines():
            if " = " in line:
                key, value = line.split(" = ", 1)
                fields.setdefault(key, []).append(value)
        if "Path" in fields["Type"] and "Upgrade" in fields["Operation"]:
            patterns.extend(fields["Target"])
    return [p for p in paths if any(fnmatch.fnmatchcase(p, pat) for pat in patterns)]


@pytest.fixture
def dispatch(tmp_path):
    presets = Path("/etc/mkinitcpio.d")
    presets.mkdir(exist_ok=True)
    for p in presets.glob("*.preset"):
        p.unlink()
    dropins = Path("/etc/mkinitcpio.conf.d")
    dropins.mkdir(exist_ok=True)
    for p in dropins.glob("*.conf"):
        p.unlink()
    Path("/etc/mkinitcpio.conf").write_text("HOOKS=(base encrypt)\n")
    (dropins/"2-hooks.conf").write_text("HOOKS+=(mdadm_udev)\n")
    (dropins/"10-hooks.conf").write_text("HOOKS=(systemd sd-encrypt)\n")
    configs = {k:tmp_path/k for k in ("plain","volume","crypt","similar")}
    for name,hooks in [("plain","base"),("volume","lvm2"),("crypt","encrypt"),("similar","lvm2extra")]:
        configs[name].write_text(f"HOOKS=({hooks})\n")
    for kernel,setup in {
        "normal":"PRESETS=(default)\n",
        "rescue":f"PRESETS=(default fallback)\nALL_config={configs['plain']}\nfallback_config={configs['volume']}\n",
        "both":f"PRESETS=(first second)\nALL_config={configs['volume']}\nsecond_config={configs['crypt']}\n",
        "plain":f"PRESETS=(default)\nALL_config={configs['similar']}\n",
    }.items(): (presets/(kernel+".preset")).write_text(setup)
    log = tmp_path/"invocation"
    mk = tmp_path/"mkinitcpio"
    mk.write_text('#!/bin/bash\nprintf "%s\\n" "$@" >> "$TRACE"\n')
    mk.chmod(0o755)
    def run(*paths):
        targets = targets_for(paths)
        if targets:
            subprocess.run(["bash","libalpm/scripts/mkinitcpio","install"], cwd=PROJECT,
                input="".join(p+"\n" for p in targets),text=True,check=True,timeout=8,
                env={**os.environ,"PATH":f"{tmp_path}:{os.environ['PATH']}","TRACE":str(log)})
        return log.read_text().splitlines() if log.exists() else []
    return run


@pytest.mark.parametrize(("paths","kernels"), [
    (["usr/bin/cryptsetup"],["both"]),
    (["usr/bin/lvm"],["both","rescue"]),
    (["usr/lib/libcryptsetup.so"],["normal"]),
    (["usr/bin/pdata_tools"],["both","rescue"]),
    (["usr/lib/systemd/systemd"],["normal"]),
    (["usr/bin/pdata_tools","usr/bin/cryptsetup","usr/bin/lvm"],["both","rescue"]),
    (["usr/bin/mdadm"],[]),
    (["usr/share/doc/lvm"],[]),
])
def test_effective_preset_configs(dispatch, paths, kernels):
    args = dispatch(*paths)
    assert args[::2] == ["-p"] * len(kernels)
    assert sorted(args[1::2]) == kernels


def test_general_change_wins(dispatch):
    assert dispatch("usr/bin/lvm","usr/lib/initcpio/install/udev") == ["-P"]
