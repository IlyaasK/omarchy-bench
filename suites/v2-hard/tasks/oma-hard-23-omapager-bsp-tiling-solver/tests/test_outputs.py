import json, os, sys, subprocess
from pathlib import Path
import pytest

PROJECT = Path("/home/omarchy/omapager-bsp-tiling-solver")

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


import random, itertools


def run(s, ok=True):
    p = subprocess.run(
        [sys.executable, "pager.py"],
        input=json.dumps(s),
        cwd=PROJECT,
        capture_output=True,
        text=True,
        timeout=3,
    )
    if not ok:
        assert p.returncode != 0
        return
    assert not p.returncode, p.stderr
    return json.loads(p.stdout)


def sample():
    return dict(
        monitors=[
            dict(name="z", x=-90, y=-71, width=161, height=114, scale=1.5),
            dict(name="a", x=81, y=17, width=307, height=181, scale=1.25),
        ],
        workspaces={"desk": "gone", "work": "a", "special:tmp": "gone"},
        outer=2,
        inner=3,
        windows=[],
    )


def assert_partition(rects, bounds, g):
    x, y, w, h = bounds
    if len(rects) == 1:
        assert rects[0] == [x, y, w, h]
        return
    a, b, c, d = rects[0]
    assert (a, b) == (x, y)
    if w >= h:
        assert d == h and c == (w - g) // 2
        rest = [x + c + g, y, w - c - g, h]
    else:
        assert c == w and d == (h - g) // 2
        rest = [x, y + d + g, w, h - d - g]
    assert_partition(rects[1:], rest, g)


def test_random_workspace_conservation():
    rng = random.Random(6841)
    for i in range(30):
        s = sample()
        s["outer"] = o = rng.randrange(5)
        s["inner"] = g = rng.randrange(4)
        counts = [rng.randrange(1, 8), rng.randrange(1, 8)]
        for ws, n in zip(("desk", "work"), counts):
            s["windows"].extend(dict(workspace=ws, id=ws + str(j)) for j in range(n))
        out = run(s)
        assert out["workspaces"] == {"desk": "z", "work": "a", "special:tmp": "z"}
        for ws, n, (x, y, w, h) in zip(
            ("desk", "work"), counts, [(-90, -71, 107, 76), (81, 17, 245, 144)]
        ):
            rows = [out["windows"][ws + str(j)] for j in range(n)]
            assert_partition(rows, [x + o, y + o, w - 2 * o, h - 2 * o], g)
            for (a, b, c, d), (e, f, h1, h2) in itertools.combinations(rows, 2):
                assert a + c <= e or e + h1 <= a or b + d <= f or f + h2 <= b


def test_hotplug_overlays_and_invalidity():
    s = sample()
    for i, (ws, mode, r) in enumerate(
        [
            ("desk", "float", [1000, -100, 9, 10]),
            ("desk", "pinned", [-10, 1000, 300, 4]),
            ("work", "fullscreen", None),
            ("special:tmp", "fullscreen", None),
            ("desk", "tile", None),
        ]
    ):
        s["windows"].append(dict(id=str(i), workspace=ws, mode=mode, rect=r))
    assert run(s)["windows"] == {
        "0": [8, -71, 9, 10],
        "1": [-90, 1, 107, 4],
        "2": [81, 17, 245, 144],
        "4": [-88, -69, 103, 72],
    }
    for change in (
        dict(inner=-1),
        dict(outer=900),
        dict(windows=s["windows"] * 2),
        dict(workspaces={}),
    ):
        run(s | change, False)
