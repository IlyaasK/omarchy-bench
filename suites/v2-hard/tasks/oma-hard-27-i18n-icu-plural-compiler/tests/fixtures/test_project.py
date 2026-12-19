from translator import translate
from parser import Parser
import pytest


def test_simple():
    assert (
        translate({"en": {"greeting": "Hi {name}"}}, "en", "greeting", {"name": "Å"})
        == "Hi Å"
    )


def test_unknown_type():
    with pytest.raises(ValueError):
        Parser("{n,date}").parse()


def test_plural():
    assert (
        translate(
            {"en": {"k": "{n, plural, one {single} other {many}}"}}, "en", "k", {"n": 1}
        )
        == "single"
    )
