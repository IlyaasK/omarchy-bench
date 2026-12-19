import json, os, sys, subprocess
from pathlib import Path
import pytest

PROJECT = Path("/home/omarchy/hyprcapture-geometry-pipeline")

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


import struct, zlib, concurrent.futures, hashlib


def png(w, h, rgb):
    sig = b"\x89PNG\r\n\x1a\n"

    def pack(k, d):
        return len(d).to_bytes(4, "big") + k + d + zlib.crc32(k + d).to_bytes(4, "big")

    rows = []
    for y in range(h):
        row = rgb[y * w * 3 : (y + 1) * w * 3]
        rows.append(
            b"\x01"
            + bytes(
                (v - (row[i - 3] if i >= 3 else 0)) % 256 for i, v in enumerate(row)
            )
        )
    return (
        sig
        + pack(b"IHDR", struct.pack(">2I5B", w, h, 8, 2, 0, 0, 0))
        + pack(b"IDAT", zlib.compress(b"".join(rows)))
        + pack(b"IEND", b"")
    )


def sample(d):
    mon = []
    for i, (x, scale, fmt) in enumerate([(-4, 1.5, "ppm"), (0, 1.25, "png")]):
        w, h = 6, 5
        rgb = bytes(
            v for y in range(h) for u in range(w) for v in (11 + u, 50 + y, 200 + i)
        )
        p = d / f"in.{fmt}"
        p.write_bytes(
            f"P6\n{w} {h}\n255\n".encode() + rgb if fmt == "ppm" else png(w, h, rgb)
        )
        mon.append(dict(image=str(p), x=x, y=1, scale=scale))
    return dict(
        monitors=mon,
        region=[-5, 0, 11, 6],
        output_scale=1.5,
        directory=str(d / "out"),
        format="ppm",
        clipboard="none",
        notification="none",
        annotations=[
            dict(rect=[1, -1, 3, 2], color=[255, 1, 1]),
            dict(rect=[2, 0, 1, 1], color=[2, 3, 4]),
        ],
    )


def exec_request(d, k, req, env=None):
    p = d / f"request{k}.json"
    p.write_text(json.dumps(req))
    return Path(
        subprocess.check_output(
            [sys.executable, "capture.py", p],
            cwd=PROJECT,
            env=env,
            text=True,
            timeout=8,
        ).strip()
    )


def test_scaled_composite_and_clipping(tmp_path):
    from fractions import Fraction as F
    from math import floor

    r = sample(tmp_path)
    path = exec_request(tmp_path, "mono", r)
    out = bytearray()
    for y in range(9):
        for x in range(17):
            color = [0, 0, 0]
            gx = -5 + F(2 * x + 1, 3)
            gy = F(2 * y + 1, 3)
            for i, (ox, s) in enumerate([(-4, F(3, 2)), (0, F(5, 4))]):
                a, b = floor((gx - ox) * s), floor((gy - 1) * s)
                if 0 <= a < 6 and 0 <= b < 5:
                    color = [11 + a, 50 + b, 200 + i]
            if y == 0 and 1 <= x < 4:
                color = [255, 1, 1]
            if (x, y) == (2, 0):
                color = [2, 3, 4]
            out.extend(color)
    assert path.read_bytes() == b"P6\n17 9\n255\n" + out


def test_concurrent_names_and_dispatch(tmp_path):
    r = sample(tmp_path)
    for name in ("notify-send", "hyprcapture-notify", "xclip", "wl-copy"):
        f = tmp_path / name
        f.write_text(
            "#!/usr/bin/env python3\nimport os,json,sys,hashlib,pathlib\np=pathlib.Path(sys.argv[0]); n=p.name\nd=sys.stdin.buffer.read() if n in ('xclip','wl-copy') else pathlib.Path(sys.argv[-1]).read_bytes()\nwith (p.parent/'events').open('a') as s: s.write(json.dumps([n,sys.argv[1:],hashlib.sha256(d).hexdigest()])+'\\n')\n"
        )
        f.chmod(0o755)
    env = os.environ | {"PATH": str(tmp_path) + ":" + os.environ["PATH"]}

    def capture(i):
        fmt, clip, note = (
            ("png", "wayland", "system") if i % 2 else ("ppm", "x11", "internal")
        )
        return exec_request(
            tmp_path, i, r | dict(format=fmt, clipboard=clip, notification=note), env
        )

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        paths = list(pool.map(capture, range(16)))
    assert sorted(int(p.stem.split("-")[1]) for p in paths) == list(range(1, 17))
    events = [
        json.loads(line) for line in (tmp_path / "events").read_text().splitlines()
    ]
    expected = []
    for p in paths:
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        if p.suffix == ".png":
            expected.extend(
                [
                    ["wl-copy", ["--type", "image/png"], h],
                    ["notify-send", ["Capture", str(p)], h],
                ]
            )
        else:
            expected.extend(
                [
                    [
                        "xclip",
                        [
                            "-selection",
                            "clipboard",
                            "-t",
                            "image/x-portable-pixmap",
                            "-i",
                        ],
                        h,
                    ],
                    ["hyprcapture-notify", [str(p)], h],
                ]
            )
    assert sorted(events) == sorted(expected)
