"""Create and edit XLSX files from the model's instructions.

Text that starts with = + - @ is stored as text, never as a formula, unless the model asks for a formula
explicitly. That stops a cell from a hostile document turning into a live formula when someone opens it.
"""
import csv
import io
import re
import zipfile

CELL_RE = re.compile(r"^([A-Za-z]{1,3})([0-9]{1,7})$")
BAD_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")
FORMULA_STARTS = ("=", "+", "-", "@")
LOSSY_PARTS = (("xl/charts/", "charts"), ("xl/drawings/", "drawings or images"),
               ("xl/pivotTables/", "pivot tables"), ("xl/media/", "images"), ("xl/vbaProject.bin", "macros"))
MAX_ROWS = 100000


def coerce(s):
    """Text from a table or CSV cell to a number when it plainly is one."""
    t = s.strip()
    if re.fullmatch(r"-?(0|[1-9]\d*)", t):
        return int(t)
    if re.fullmatch(r"-?(0|[1-9]\d*)\.\d+", t):
        return float(t)
    return s


def put(cell, value):
    """Set a cell without ever letting plain text become a formula."""
    cell.value = value
    if isinstance(value, str) and value.startswith(FORMULA_STARTS):
        cell.data_type = "s"


def sheet_name(raw, taken):
    name = BAD_SHEET_CHARS.sub("", raw or "").strip().strip("'")[:31] or "Sheet"
    base, n = name, 2
    while name.lower() in {t.lower() for t in taken}:
        suffix = f" {n}"
        name, n = base[:31 - len(suffix)] + suffix, n + 1
    return name


def parse_sections(md):
    """[(name, rows)] from Markdown: '## Name' starts a sheet; pipe tables or CSV lines are rows."""
    sections, name, rows = [], None, []

    def close():
        if rows or name is not None:
            sections.append((name, list(rows)))

    for line in md.splitlines():
        if re.match(r"^#{1,3}\s+\S", line):
            close()
            name, rows = re.sub(r"^#{1,3}\s+", "", line).strip(), []
        elif not line.strip():
            continue
        elif "|" in line and line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue  # the |---|---| separator row
            rows.append(cells)
        else:
            try:
                rows.append(next(csv.reader([line])))
            except (csv.Error, StopIteration):
                rows.append([line])
    close()
    return [s for s in sections if s[1]] or [("Sheet1", [])]


def markdown_to_xlsx(md, dst):
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for raw, rows in parse_sections(md):
        ws = wb.create_sheet(sheet_name(raw, [s.title for s in wb.worksheets]))
        for r, cells in enumerate(rows[:MAX_ROWS], 1):
            for c, text in enumerate(cells[:200], 1):
                put(ws.cell(row=r, column=c), coerce(text))
        for cell in ws[1] if rows else ():
            cell.font = Font(bold=True)
        for c in range(1, min(max((len(r) for r in rows), default=0), 200) + 1):
            width = max((len(str(ws.cell(row=r, column=c).value or "")) for r in range(1, min(len(rows), 200) + 1)),
                        default=8)
            ws.column_dimensions[get_column_letter(c)].width = min(max(width + 2, 8), 60)
    wb.save(dst)


def lossy_parts(src):
    """Parts of an existing workbook that openpyxl cannot keep when it saves."""
    try:
        with zipfile.ZipFile(src) as z:
            names = z.namelist()
    except (zipfile.BadZipFile, OSError):
        return []
    return sorted({label for prefix, label in LOSSY_PARTS if any(n.startswith(prefix) for n in names)})


def apply_xlsx_edits(src, ops, dst):
    """ops: set / formula / append_row / add_sheet / delete_row. Returns (applied_count, [problems])."""
    import openpyxl

    wb = openpyxl.load_workbook(src)
    applied, problems = 0, []
    for op in ops:
        try:
            kind = op["op"]
            if kind == "add_sheet":
                wb.create_sheet(sheet_name(str(op["name"]), [s.title for s in wb.worksheets]))
                applied += 1
                continue
            ws = wb[op["sheet"]] if op.get("sheet") else wb.worksheets[0]
            if kind in ("set", "formula"):
                m = CELL_RE.match(str(op["cell"]))
                if not m or int(m.group(2)) > 1048576:
                    raise ValueError("bad cell address")
                cell = ws[f"{m.group(1).upper()}{m.group(2)}"]
                if kind == "formula":
                    f = str(op["formula"])
                    cell.value = f if f.startswith("=") else "=" + f
                else:
                    v = op["value"]
                    put(cell, coerce(v) if isinstance(v, str) else v)
            elif kind == "append_row":
                ws.append([coerce(v) if isinstance(v, str) else v for v in op["values"]])
                for cell in ws[ws.max_row]:
                    if isinstance(cell.value, str) and cell.value.startswith(FORMULA_STARTS):
                        cell.data_type = "s"
            elif kind == "delete_row":
                n = int(op["row"])
                if n < 1:
                    raise ValueError("bad row")
                ws.delete_rows(n)
            else:
                raise ValueError(f"unknown op {kind!r}")
            applied += 1
        except (KeyError, ValueError, TypeError, AttributeError, IndexError) as e:
            problems.append(f"{op!r}: {type(e).__name__}")
    wb.save(dst)
    return applied, problems


def csv_safe(text):
    """Re-write CSV so no text cell can run as a formula when the file is opened in a spreadsheet."""
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error:
        return text
    number = re.compile(r"^[+-]?\d+([.,]\d+)*([eE][+-]?\d+)?%?$")
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    for row in rows:
        w.writerow(["'" + c if c.startswith(FORMULA_STARTS + ("\t", "\r")) and not number.match(c.strip()) else c
                    for c in row])
    return out.getvalue()
