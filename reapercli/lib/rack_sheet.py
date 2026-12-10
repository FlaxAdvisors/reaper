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


_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
       "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
       "p": "http://schemas.openxmlformats.org/package/2006/relationships"}
_M = "{%s}" % _NS["m"]


def _col_row(ref: str):
    letters = "".join(ch for ch in ref if ch.isalpha()).upper()
    digits = "".join(ch for ch in ref if ch.isdigit())
    c = 0
    for ch in letters:
        c = c * 26 + (ord(ch) - 64)
    return c, int(digits)


def _text_of(el) -> str:
    """Concatenated <t> text of an <si>/<is>, rich-text runs included (not phonetic <rPh>)."""
    skip = {id(t) for rph in el.iter(_M + "rPh") for t in rph.iter(_M + "t")}
    return "".join(t.text or "" for t in el.iter(_M + "t") if id(t) not in skip)


def _sheet_cells(zf, path, shared):
    """{(col,row): (kind, value)} kind 's' = text, 'n' = number/other, for rows 1..20, cols 1..3."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(zf.read(path))
    cells = {}
    for c in root.iter(_M + "c"):
        col, row = _col_row(c.get("r", ""))
        if row > 20 or col > 3:
            continue
        t = c.get("t", "n")
        if t == "inlineStr":
            is_ = c.find(_M + "is")
            cells[(col, row)] = ("s", _text_of(is_) if is_ is not None else "")
            continue
        v = c.find(_M + "v")
        if v is None or v.text is None:
            continue
        if t == "s":
            cells[(col, row)] = ("s", shared[int(v.text)])
        elif t == "str":
            cells[(col, row)] = ("s", v.text)
        elif t == "b":
            cells[(col, row)] = ("n", "TRUE" if v.text == "1" else "FALSE")
        elif t == "e":
            cells[(col, row)] = ("n", v.text)
        else:
            cells[(col, row)] = ("n", v.text)
    return cells


def read_tabs(xlsx_path, tabs: list) -> list:
    import posixpath
    import xml.etree.ElementTree as ET
    import zipfile
    with zipfile.ZipFile(xlsx_path) as zf:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = {r.get("Id"): r.get("Target") for r in
                ET.fromstring(zf.read("xl/_rels/workbook.xml.rels")).iter("{%s}Relationship" % _NS["p"])}
        sheets = []
        for sh in wb.find(_M + "sheets"):
            tgt = rels[sh.get("{%s}id" % _NS["r"])]
            path = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath("xl/" + tgt)
            sheets.append((sh.get("name"), path))
        shared = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            shared = [_text_of(si) for si in sst.iter(_M + "si")]
        res = []
        for n in tabs:
            if n < 1 or n > len(sheets):
                raise ValueError(f"tab {n}: workbook has {len(sheets)} tabs")
            title, path = sheets[n - 1]
            cells = _sheet_cells(zf, path, shared)
            b1 = cells.get((2, 1))
            if b1 is None or b1[0] != "s" or not b1[1].strip():
                raise ValueError(f"tab {n} ({title}): B1 rack S/N must be text "
                                 f"(leading zeros are lost in a number), got "
                                 f"{None if b1 is None else b1[1]!r}")
            hdr = [(cells.get((c, 4), ("s", ""))[1]).strip().upper() for c in (1, 2, 3)]
            if hdr != ["LEFT", "CENTER", "RIGHT"]:
                raise ValueError(f"tab {n} ({title}): A4:C4 must be LEFT CENTER RIGHT, got {hdr}")
            grid = [[cells.get((c, r), ("s", ""))[1].strip() for c in (1, 2, 3)]
                    for r in range(5, 21)]
            res.append({"tab": n, "title": title, "rack_sn": b1[1].strip(), "grid": grid})
        return res
