from policy import retention
from objects import Objects, SIZE
from catalog import Catalog


def test_empty(tmp_path):
    with Catalog(tmp_path) as c:
        assert c.refs() == {} and c.rows == {}


def test_round_trip(tmp_path):
    o = Objects(tmp_path)
    k = o.store(bytes(range(255)))
    assert o.read(k) == bytes(range(255))


def test_no_retention():
    assert retention(["2025-01-01T10:00:00Z"], [0, 0, 0]) == set()


def test_all_tiers():
    assert retention(["2025-01-01T10:00:00Z"], [1, 1, 1]) == {"2025-01-01T10:00:00Z"}


from inspect_store import Difference, compare, usage
from snapshots import snapshot


def test_path_comparison_is_sorted_and_checks_order():
    old = {"a": ["2", "1"], "d": [], "shared": ["x"]}
    new = {"a": ["1", "2"], "b": ["2"], "shared": ["x"]}
    assert list(compare(old, new)) == [
        Difference("a", "changed"),
        Difference("b", "added"),
        Difference("d", "removed"),
    ]


def test_picker_usage(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "manual").write_bytes(b"help")
    (source / "empty").touch()
    key = "2024-12-01T10:00:00Z"
    with Catalog(tmp_path / "repo") as cat:
        snapshot(cat, source, key)
        assert usage(cat, key) == dict(
            files=2, logical_bytes=4, distinct_blocks=1, stored_bytes=4
        )
