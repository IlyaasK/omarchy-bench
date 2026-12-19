import json, os, sys, subprocess
from pathlib import Path
import pytest

PROJECT = Path("/home/omarchy/dictation-streaming-ast-cleaner")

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


import random


def pack(text):
    return [
        dict(text=t, start=i * 13 + 2, end=i * 13 + 12)
        for i, t in enumerate(text.split())
    ]


def send(packets):
    p = subprocess.run(
        [sys.executable, "dictate.py"],
        cwd=PROJECT,
        input="".join(json.dumps(x) + "\n" for x in packets),
        text=True,
        capture_output=True,
        timeout=4,
    )
    assert p.returncode == 0, p.stderr
    return [json.loads(x) for x in p.stdout.splitlines()]


def chunked(text, seed):
    words = pack(text)
    rng = random.Random(seed)
    packets = []
    while words:
        n = rng.randrange(1, 6)
        packets.append({"words": words[:n]})
        words = words[n:]
    return send(packets + [{"finish": True}])[0]


def test_replacements_align_on_original_interval():
    text = "use old flag with old flag today actually replace old flag with -v ./Run NOW end replace question mark"
    for seed in range(9):
        r = chunked(text, seed)
        assert r["text"] == "Use old flag with -v ./Run NOW today?"
        q = r["words"]
        assert [(w["start"], w["end"]) for w in q] == [
            (2, 12),
            (15, 25),
            (28, 38),
            (41, 51),
            (54, 61),
            (61, 69),
            (69, 77),
            (80, 90),
        ]


def test_history_and_code_spans():
    text = "first period second period third period scratch that scratch that /Etc new paragraph bad no wait code mode aFlag end scratch that --Raw end code period"
    for seed in range(12):
        r = chunked(text, seed)
        assert r["text"] == "First. /Etc.\n\naFlag end scratch that --Raw."
        assert all(w["end"] <= v["start"] for w, v in zip(r["words"], r["words"][1:]))
        for w in r["words"]:
            original = pack(text)[(w["start"] - 2) // 13]
            assert (
                original["end"] == w["end"]
                and original["text"].casefold() == w["text"].rstrip(".").casefold()
            )


def test_packet_failure_does_not_change_history():
    packets = [
        {"words": pack("ready")},
        {
            "words": [
                {"text": "later", "start": 20, "end": 25},
                {"text": "bad", "start": 19, "end": 27},
            ]
        },
        {"finish": True},
        {"finish": True},
    ]
    assert send(packets) == [
        {"error": "invalid input"},
        dict(text="Ready.", words=[dict(text="Ready.", start=2, end=12)]),
        dict(text="", words=[]),
    ]


def test_unterminated_and_composed_edits():
    assert (
        chunked(
            "a a actually replace a with b c end replace actually replace b c with d end replace",
            13,
        )["text"]
        == "A d."
    )
    assert (
        chunked("say actually replace bird with", 2)["text"]
        == "Say actually replace bird with."
    )


def test_preview_is_revisable():
    words = pack("draft no wait final")
    results = send(
        [
            dict(words=words[:1]),
            dict(preview=True),
            dict(words=words[1:]),
            dict(preview=True),
            dict(finish=True),
        ]
    )
    assert [r["text"] for r in results] == ["Draft.", "Final.", "Final."]
