from geometry import Rect
from scene import monitors
import pytest


def test_split_square():
    a, b = Rect(0, 0, 10, 10).split(0)
    assert a.as_list() == [0, 0, 5, 10] and b.as_list() == [5, 0, 5, 10]


def test_inset():
    assert Rect(-10, 0, 50, 40).inset(5) == Rect(-5, 5, 40, 30)


def test_empty_topology():
    with pytest.raises(ValueError):
        monitors([])


def test_place_inside():
    assert Rect(5, 6, 50, 40).place(Rect(0, 1, 7, 8)) == Rect(5, 7, 7, 8)


from session import Session, replay
import json


@pytest.fixture
def initial():
    return dict(
        monitors=[dict(name="DP", width=100, height=100, x=0, y=0, scale=1)],
        workspaces={"one": "DP", "two": "DP"},
        windows=[],
        outer=0,
        inner=0,
    )


def test_frame_ownership(initial):
    session = Session(initial)
    initial["workspaces"].clear()
    frame = session.frame
    frame["workspaces"].clear()
    assert session.frame["workspaces"] == {"one": "DP", "two": "DP"}


def test_transaction_rollback(initial):
    session = Session(initial)
    with pytest.raises(ValueError):
        session.transact(
            [
                {"op": "open", "window": {"workspace": "one", "id": "w"}},
                {"op": "close", "id": "missing"},
            ]
        )
    assert session.revision == 0 and session.scene["windows"] == []


def test_workspace_move(initial):
    session = Session(initial)
    result = session.transact(
        [
            dict(op="open", window=dict(workspace="one", id="w")),
            dict(op="move", id="w", workspace="two"),
            dict(op="gaps", inner=2, outer=4),
        ]
    )
    assert result["windows"]["w"] == [4, 4, 92, 92]
    assert session.scene["windows"][0]["workspace"] == "two"
    assert session.transact([dict(op="close", id="w")])["windows"] == {}


def test_replay_bad_packet(initial):
    rows = list(
        replay(["{}", json.dumps({"snapshot": initial}), "{bad", '{"events":[]}'])
    )
    assert [r["revision"] for r in rows] == [None, 0, 0, 1]
    assert "error" in rows[0] and "error" in rows[2]
