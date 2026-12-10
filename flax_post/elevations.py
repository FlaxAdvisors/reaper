"""Rack elevation templates and the Excel paste that fills them.

The dict shape ({"template","columns","rows","slots"}) is what flax_control's
order-archive rack_info validates; post does not import flax_control (lane rule).
A slot key is f"{ou:02d}{col}". Grid row 0 is the TOP row.
"""
import re

TEMPLATES = {
    "ocp-48-3x16": {
        "columns": ["L", "C", "R"],
        "rows": [37, 35, 33, 31, None, 26, 24, 22, 20, 18, 16, 14, 12, None, 7, 5, 3, 1],
    },
}


def parse_paste(text: str) -> list:
    """Excel paste -> rows of trimmed cells; trailing truly empty lines dropped (a tab-only
    line is an empty row of cells and is kept), short rows padded."""
    lines = re.split(r"\r?\n", text or "")
    while lines and lines[-1] == "":
        lines.pop()
    rows = [[c.strip() for c in ln.split("\t")] for ln in lines]
    width = max((len(r) for r in rows), default=0)
    return [r + [""] * (width - len(r)) for r in rows]


def expand(template: str, grid: list) -> dict:
    t = TEMPLATES.get(template)
    if t is None:
        raise ValueError("unknown elevation template %r" % (template,))
    ous = [r for r in t["rows"] if r is not None]
    cols = t["columns"]
    if len(grid) != len(ous):
        raise ValueError("expected %d rows, got %d" % (len(ous), len(grid)))
    slots, seen = {}, {}
    for i, (ou, row) in enumerate(zip(ous, grid)):
        if len(row) != len(cols):
            raise ValueError("row %d: expected %d columns, got %d" % (i + 1, len(cols), len(row)))
        for col, cell in zip(cols, row):
            sn = (cell or "").strip()
            if not sn:
                continue
            key = f"{ou:02d}{col}"
            if sn in seen:
                raise ValueError("serial %s appears twice (%s and %s)" % (sn, seen[sn], key))
            seen[sn] = key
            slots[key] = sn
    return {"template": template, "columns": list(cols), "rows": list(t["rows"]), "slots": slots}
