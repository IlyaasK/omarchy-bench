import os
import subprocess
from pathlib import Path

import pytest

PROJECT = Path("/home/omarchy/arch-install-scripts")
UPSTREAM_TESTS = sorted(Path("/tests/fixtures/upstream_tests").glob("test_*"))


@pytest.fixture
def generate(tmp_path):
    root = tmp_path / "stage"
    root.mkdir()
    program = tmp_path / "genfstab"
    with program.open("wb") as handle:
        subprocess.run(["m4", "-P", str(PROJECT / "genfstab.in")], stdout=handle, check=True, cwd=PROJECT)
    for name, script in {
        "mountpoint": "exit 0",
        "findmnt": """case "$1" in
    -Recvruno) cat "$MOUNTS";;
    -funcevo) printf '%s\\n' "$INSTALL/rootfs";;
    *) [[ "$1" = /dev/root ]];;
esac""",
        "lsblk": """[[ "$3" = /dev/root && "$2" = UUID ]] && echo 09f8 || exit 0""",
    }.items():
        f = tmp_path / name
        f.write_text("#!/bin/bash\n" + script + "\n")
        f.chmod(0o755)
    mounts = tmp_path / "mounts"
    def run(rows, *options):
        mounts.write_text("".join(f"{src} {root}{target} {fs} {opts} {fsroot}\n" for src,target,fs,opts,fsroot in rows))
        proc = subprocess.run(["bash", program, *options, root], check=True, capture_output=True,
            text=True, timeout=5, env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
                                      "MOUNTS": str(mounts), "INSTALL": str(root)})
        entries = [line.split() for line in proc.stdout.splitlines() if line.strip() and not line.startswith("#")]
        return {parts[1]:parts for parts in entries}
    return run


@pytest.mark.parametrize("opts", ["rw,subvolid=303,compress=zstd,subvol=/@home",
                                  "subvol=/@home,rw,subvolid=303,compress=zstd"])
def test_named_subvolume_survives_rollback(generate, opts):
    entries = generate([("/dev/root","/home","btrfs",opts,"/@home")], "-U")
    assert entries["/home"][:3] == ["UUID=09f8", "/home", "btrfs"]
    assert set(entries["/home"][3].split(",")) == {"rw", "compress=zstd", "subvol=/@home"}


def test_id_is_the_only_selector(generate):
    row = generate([("/dev/root","/by-id","btrfs","rw,subvolid=411,compress=zstd","/")])["/by-id"]
    assert set(row[3].split(",")) == {"rw", "subvolid=411", "compress=zstd"}


def test_bind_and_subvolume_together(generate):
    rows = generate([("/dev/root","","btrfs","rw,subvol=/@,subvolid=256","/@"),
                     ("/dev/data","/srv/docs","ext4","rw,nosuid","/user/docs"),
                     ("/dev/data","/archive","ext4","rw","/")])
    assert rows["/srv/docs"][:3] == ["/rootfs/user/docs","/srv/docs","none"]
    assert set(rows["/srv/docs"][3].split(",")) == {"rw","nosuid","bind"}
    assert rows["/srv/docs"][-2:] == ["0","0"]
    assert rows["/archive"][:4] == ["/dev/data","/archive","ext4","rw"]
    assert rows["/"][:4] == ["/dev/root","/","btrfs","rw,subvol=/@"]


def test_upstream_option_helpers():
    assert len(UPSTREAM_TESTS) == 3, f"expected 3 pinned upstream tests, got {UPSTREAM_TESTS}"
    for path in UPSTREAM_TESTS:
        subprocess.run(["bash", str(path)], cwd=PROJECT, check=True, timeout=8)
