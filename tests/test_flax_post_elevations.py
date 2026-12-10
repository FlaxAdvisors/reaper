"""flax_post.elevations: rack elevation templates and the Excel paste."""
import pytest

from flax_post import elevations


def _grid(fill="SN-X"):
    return [[f"{fill}{r}{c}" for c in range(3)] for r in range(16)]


def test_expand_maps_grid_top_first():
    g = _grid()
    g[0][0], g[15][2] = "SN-A1", "SN-B1"
    e = elevations.expand("ocp-48-3x16", g)
    assert e["template"] == "ocp-48-3x16" and e["columns"] == ["L", "C", "R"]
    assert e["slots"]["37L"] == "SN-A1" and e["slots"]["01R"] == "SN-B1"
    assert e["rows"] == [37, 35, 33, 31, None, 26, 24, 22, 20, 18, 16, 14, 12, None, 7, 5, 3, 1]
    assert len(e["slots"]) == 48
    # a row after a gap maps to the next non-None OU
    assert e["slots"]["26L"] == "SN-X40"


def test_parse_paste_trims_excel_paste():
    text = "SN-A1\t SN-A2 \tSN-A3\r\n" * 16 + "\r\n"
    assert elevations.parse_paste(text) == [["SN-A1", "SN-A2", "SN-A3"]] * 16


def test_parse_paste_pads_short_rows():
    assert elevations.parse_paste("a\tb\nc\n") == [["a", "b"], ["c", ""]]


def test_expand_blank_cell_is_empty_slot():
    g = _grid()
    g[3][1] = ""
    e = elevations.expand("ocp-48-3x16", g)
    assert "31C" not in e["slots"] and len(e["slots"]) == 47


def test_expand_rejects_15_rows_and_dup_serial():
    with pytest.raises(ValueError, match="16 rows"):
        elevations.expand("ocp-48-3x16", _grid()[:15])
    g = _grid()
    g[5][2] = g[0][0] = "SN-DUP"
    with pytest.raises(ValueError, match="SN-DUP"):
        elevations.expand("ocp-48-3x16", g)


def test_expand_rejects_unknown_template_and_wrong_columns():
    with pytest.raises(ValueError, match="template"):
        elevations.expand("nope", _grid())
    with pytest.raises(ValueError, match="3 columns"):
        elevations.expand("ocp-48-3x16", [r[:2] for r in _grid()])


def test_parse_paste_keeps_tab_only_rows_and_trailing_tab():
    # an Excel copy of an empty bottom row is "\t\t", not an empty line
    text = "SN1\t\t\n" + "\t\t\n" * 14 + "\t\t"
    rows = elevations.parse_paste(text)
    assert len(rows) == 16 and rows[0] == ["SN1", "", ""] and rows[15] == ["", "", ""]
    # only truly empty trailing lines are dropped
    assert len(elevations.parse_paste(text + "\n\n")) == 16
    # a trailing tab on the last cell is kept as an empty cell
    assert elevations.parse_paste("a\tb\t\n") == [["a", "b", ""]]
