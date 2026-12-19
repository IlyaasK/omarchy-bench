import pytest
from query import Parser, matches


def test_plain_search():
    assert matches(Parser("reader").parse(), dict(subject="Feed Reader", body=""))


def test_empty_invalid():
    with pytest.raises(ValueError):
        Parser("").parse()


def test_single_negation():
    assert matches(Parser("not apple").parse(), dict(subject="Orange", body=""))


def test_phrase():
    assert Parser('"Release notes"').parse() == ("text", "release notes")
