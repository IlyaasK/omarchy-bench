from tree import rewrite
from history import headers
import json


def test_root_relative_preserved():
    raw = b'{"entryPoints": {"panel": "Panel.qml"}}\n'
    assert rewrite(raw, "plugins/a") == raw


def test_simple_manifest():
    data = rewrite(b'{"entryPoints":{"panel":"plugins/a/Panel.qml"}}', "plugins/a")
    assert json.loads(data)["entryPoints"]["panel"] == "Panel.qml"


def test_header_parents():
    raw = b"tree 12\nparent 34\nauthor A\ncommitter B\n\nline one\n\nline two\n"
    assert headers(raw) == (
        ["34"],
        [b"author A", b"committer B"],
        b"line one\n\nline two\n",
    )


from example import main as generate
from gitio import Git


def test_demo_repository(tmp_path):
    root = tmp_path / "demo"
    generate(root)
    repo = Git(root)
    assert repo.oid("branch", "--show-current") == "main"
    assert len(repo.oid("rev-list", "--parents", "-1", "HEAD").split()) == 3
    assert {p.name for p in (root / "plugins").iterdir()} == {"clock", "mail", "tray"}
    assert repo.oid("status", "--porcelain") == ""
