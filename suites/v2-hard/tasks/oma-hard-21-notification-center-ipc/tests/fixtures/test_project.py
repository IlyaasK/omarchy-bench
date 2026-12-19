import pytest
from broker import Broker
from journal import Journal
from protocol import notification, decode, encode


def test_roundtrip():
    obj = {"jsonrpc": "2.0", "method": "groups", "id": 7}
    assert decode(encode(obj)) == (7, "groups", {})


def test_first_message(tmp_path):
    b = Broker(Journal(tmp_path / "state", 3))
    assert b.request("notify", dict(app="desk", body="hello")) == 1
    assert b.request("groups", {})["desk"][0]["body"] == "hello"


def test_unknown_method(tmp_path):
    with pytest.raises(KeyError):
        Broker(Journal(tmp_path / "state", 3)).request("unknown", {})


def test_invalid_urgency():
    with pytest.raises(ValueError):
        notification("a", "b", 2)


from notifyctl import select


def test_history_filters_and_order():
    groups = {"α": [{"id": 1}, {"id": 5}], "β": [{"id": 3}]}
    assert select(groups) == [{"id": 1}, {"id": 3}, {"id": 5}]
    assert select(groups, "α", after=2) == [{"id": 5}]
    assert select(groups, limit=0) == []
    assert select(groups, limit=2) == [{"id": 3}, {"id": 5}]
