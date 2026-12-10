"""Read the integrator's rack workbook: one tab per rack, B1 = rack SN, A4:C4 =
LEFT/CENTER/RIGHT, rows 5..20 cols A..C = 16 rows x 3 node serials (row 5 = top)."""


def parse_tabs(spec: str) -> list:
    """'1', '2-9', '1,3-4' -> 1-based tab numbers, in the order given."""
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"empty item in tab spec {spec!r}")
        if "-" in part:
            lo, _, hi = part.partition("-")
            lo, hi = int(lo), int(hi)
            if lo < 1 or hi < lo:
                raise ValueError(f"bad tab range {part!r}")
            out.extend(range(lo, hi + 1))
        else:
            n = int(part)
            if n < 1:
                raise ValueError(f"tabs are 1-based: {part!r}")
            out.append(n)
    return out


def read_tabs(xlsx_path, tabs: list) -> list:
    from openpyxl import load_workbook
    wb = load_workbook(xlsx_path, read_only=False, data_only=True)
    try:
        sheets = wb.worksheets
        res = []
        for n in tabs:
            if n < 1 or n > len(sheets):
                raise ValueError(f"tab {n}: workbook has {len(sheets)} tabs")
            ws = sheets[n - 1]
            sn = ws["B1"].value
            if not isinstance(sn, str) or not sn.strip():
                raise ValueError(f"tab {n} ({ws.title}): B1 rack S/N must be text "
                                 f"(leading zeros are lost in a number), got {sn!r}")
            hdr = [str(ws.cell(4, c).value or "").strip().upper() for c in (1, 2, 3)]
            if hdr != ["LEFT", "CENTER", "RIGHT"]:
                raise ValueError(f"tab {n} ({ws.title}): A4:C4 must be LEFT CENTER RIGHT, got {hdr}")
            grid = [[str(ws.cell(r, c).value).strip() if ws.cell(r, c).value is not None else ""
                     for c in (1, 2, 3)] for r in range(5, 21)]
            res.append({"tab": n, "title": ws.title, "rack_sn": sn.strip(), "grid": grid})
        return res
    finally:
        wb.close()
