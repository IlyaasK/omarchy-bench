from words import Word, validate
from transcript import Transcript
from render import render
import pytest


def test_simple():
    assert render(Transcript().apply([Word("hello", 1, 3)])) == dict(
        text="Hello.", words=[dict(text="Hello.", start=1, end=3)]
    )


def test_bad_intervals():
    with pytest.raises(ValueError):
        validate([dict(text="ok", start=2, end=4)], 3)


def test_empty():
    assert render([]) == dict(text="", words=[])


from captions import Cue, clock, cues, webvtt


def test_caption_split_at_pause():
    ws = [
        dict(text="Go", start=10, end=100),
        dict(text="now.", start=110, end=120),
        dict(text="Next", start=900, end=950),
    ]
    assert list(cues(ws)) == [Cue(10, 120, "Go now."), Cue(900, 950, "Next")]


def test_vtt_escapes_verbatim_command():
    expected = "WEBVTT\n\n1\n00:00:00.010 --> 00:00:01.100\ncat &lt; file\n\n"
    assert webvtt([Cue(10, 1100, "cat < file")]) == expected


def test_zero_length_caption_clock():
    assert clock(3600000) == "01:00:00.000"
