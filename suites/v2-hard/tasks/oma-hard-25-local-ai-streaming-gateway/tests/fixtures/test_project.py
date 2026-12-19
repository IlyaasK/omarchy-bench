from frames import events
from quota import Quotas


def test_done():
    assert list(events([b"data: [DONE]\n\n"])) == [b"data: [DONE]\n\n"]


def test_comment():
    assert list(events([b": ping\n\n"])) == []


def test_burst_limit():
    q = Quotas(2, 0)
    assert [q.admit("same") for _ in range(3)] == [True, True, False]


from local_backend import deltas, packet, completion
import json


def test_preview_deltas():
    parts = list(deltas("local", ["a", "\n", "ü"]))
    assert [p["choices"][0]["delta"] for p in parts] == [
        {"content": "a"},
        {"content": "\n"},
        {"content": "ü"},
        {},
    ]
    assert parts[-1]["choices"][0]["finish_reason"] == "stop"
    for p in parts:
        data = packet(p)
        assert list(events([data])) == [data]
        assert json.loads(data[6:]) == p


def test_ordinary_preview():
    result = completion("local", "pi π")
    assert result["choices"][0]["message"] == {"role": "assistant", "content": "pi π"}
