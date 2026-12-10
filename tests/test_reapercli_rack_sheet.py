"""rack_sheet: the integrator workbook reader."""
import pytest

pytest.importorskip("openpyxl")
from openpyxl import Workbook  # noqa: E402

from reapercli.lib import rack_sheet  # noqa: E402


def make_book(path, sns=("000001", "000002"), header=("LEFT", "CENTER", "RIGHT")):
    wb = Workbook()
    wb.remove(wb.active)
    for i, sn in enumerate(sns, 1):
        ws = wb.create_sheet(f"P00{i} - Shipped 1")
        ws["A1"], ws["B1"] = "S/N:", sn
        for c, h in enumerate(header, 1):
            ws.cell(4, c, h)
        for r in range(5, 21):
            for c in range(1, 4):
                ws.cell(r, c, f"SN-{i}-{r}-{c}")
    wb.save(path)


def test_parse_tabs():
    assert rack_sheet.parse_tabs("1") == [1]
    assert rack_sheet.parse_tabs("2-4") == [2, 3, 4]
    assert rack_sheet.parse_tabs("1,3-4") == [1, 3, 4]


def test_read_tabs_shape(tmp_path):
    f = tmp_path / "r.xlsx"
    make_book(f)
    from openpyxl import load_workbook
    wb = load_workbook(f)
    wb.worksheets[0]["B7"] = None
    wb.worksheets[0]["C8"] = "  SN-pad  "
    wb.save(f)
    [t] = rack_sheet.read_tabs(f, [1])
    assert t["rack_sn"] == "000001" and t["tab"] == 1 and t["title"].startswith("P001")
    assert len(t["grid"]) == 16 and all(len(r) == 3 for r in t["grid"])
    assert t["grid"][0] == ["SN-1-5-1", "SN-1-5-2", "SN-1-5-3"]
    assert t["grid"][2][1] == ""
    assert t["grid"][3][2] == "SN-pad"


def test_numeric_rack_sn_refused(tmp_path):
    f = tmp_path / "r.xlsx"
    make_book(f, sns=(1831,))
    with pytest.raises(ValueError, match="tab 1"):
        rack_sheet.read_tabs(f, [1])


def test_header_row_checked(tmp_path):
    f = tmp_path / "r.xlsx"
    make_book(f, header=("LEFT", "RIGHT", "CENTER"))
    with pytest.raises(ValueError, match="LEFT CENTER RIGHT"):
        rack_sheet.read_tabs(f, [1])
    make_book(f, header=("left", "Center", "RIGHT"))
    assert rack_sheet.read_tabs(f, [1])


def test_tab_out_of_range(tmp_path):
    f = tmp_path / "r.xlsx"
    make_book(f)
    with pytest.raises(ValueError, match="2 tabs"):
        rack_sheet.read_tabs(f, [3])
