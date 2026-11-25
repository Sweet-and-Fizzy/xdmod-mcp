import pytest

from xdmod_mcp.names import Ambiguous, NoMatch, match


def test_match_prefers_exact_then_contains():
    vals = [{"id": "1", "name": "Frearson"}, {"id": "2", "name": "Frearson GPU"}]
    assert match(vals, "frearson") == "1"
    assert match(vals, "gpu") == "2"


def test_match_reports_ambiguity_with_candidates():
    with pytest.raises(Ambiguous) as e:
        match([{"id": "1", "name": "Smith, A"}, {"id": "2", "name": "Smith, B"}], "smith")
    assert e.value.candidates == ["Smith, A", "Smith, B"]


def test_match_lists_at_most_ten_candidates():
    vals = [{"id": str(i), "name": f"Smith {i}"} for i in range(15)]
    with pytest.raises(Ambiguous) as e:
        match(vals, "smith")
    assert len(e.value.candidates) == 10


def test_match_with_no_candidate():
    with pytest.raises(NoMatch):
        match([{"id": "1", "name": "Frearson"}], "zzz")
