"""A printable PDF of the round report (task 12.2), written with the standard library.

Landscape A4 in Helvetica (a PDF base font, so nothing is embedded). A report for one run has a
summary block and a table with one row per round; a report for many runs has one row per run.
Tables repeat their header on every page and right-align numbers. The signed JSON is the record;
the PDF carries the signing key id and the command that checks both files.
"""
from __future__ import annotations

import time

W, H, M = 842, 595, 40                     # landscape A4, margin
# Helvetica and Helvetica-Bold advance widths for characters 32-126 (Adobe AFM, 1/1000 em)
_REG = [278, 278, 355, 556, 556, 889, 667, 222, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556,
        556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278,
        500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469,
        556, 222, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500,
        278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]
_BOLD = [278, 333, 474, 556, 556, 889, 722, 278, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556,
         556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278,
         556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584,
         556, 278, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556,
         333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584]
# Warm paper, dark brown ink, one muted tone for labels, hairline rules; no fills besides the page.
PAPER, INK, MUTED, RULE = "0.965 0.945 0.906", "0.180 0.165 0.141", "0.549 0.506 0.447", "0.851 0.812 0.745"


def text_width(s: str, size: float, bold: bool = False) -> float:
    table = _BOLD if bold else _REG
    return sum(table[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in s) * size / 1000


def _esc(s: str) -> str:
    s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _fit(s: str, width: float, size: float, bold: bool = False) -> str:
    if text_width(s, size, bold) <= width:
        return s
    while s and text_width(s + "...", size, bold) > width:
        s = s[:-1]
    return s + "..."


def _wrap(s: str, width: float, size: float) -> list[str]:
    out, line = [], ""
    for word in s.split():
        trial = f"{line} {word}" if line else word
        if line and text_width(trial, size) > width:
            out.append(line)
            line = word
        else:
            line = trial
    return out + ([line] if line else [])


class _Page:
    def __init__(self):
        self.ops: list[str] = []

    def text(self, x, y, s, size=9, bold=False, colour=INK, align="left"):
        if align == "right":
            x -= text_width(s, size, bold)
        elif align == "center":
            x -= text_width(s, size, bold) / 2
        self.ops.append(f"{colour} rg BT /{'F2' if bold else 'F1'} {size} Tf {x:.2f} {y:.2f} Td ({_esc(s)}) Tj ET")

    def rect(self, x, y, w, h, colour):
        self.ops.append(f"{colour} rg {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")

    def line(self, x1, y1, x2, y2, colour=RULE, width=0.5):
        self.ops.append(f"{colour} RG {width} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")


def _usd(v) -> str:
    return "-" if v is None else f"${v:.4f}"


def _num(v, fmt: str) -> str:
    return "-" if v is None else format(v, fmt)


def _mb(b) -> str:
    return "-" if not b else f"{b / 1e6:.2f} MB"


def _utc(t, short: bool = False) -> str:
    if t is None:
        return "-"
    return time.strftime("%d %b %H:%M UTC" if short else "%Y-%m-%d %H:%M UTC", time.gmtime(t))


def _cell(page: "_Page", x: float, w: float, align: str, y: float, s: str, size: float, colour: str) -> None:
    """Draw s in a column at x of width w: l = left, c = centre, r = right (numbers)."""
    pos = {"l": (x, "left"), "c": (x + w / 2, "center"), "r": (x + w, "right")}[align]
    page.text(pos[0], y, s, size, False, colour, pos[1])


def _table_spec(report: dict):
    runs = report.get("runs", [])
    if len(runs) == 1 and "per_round" in runs[0]:
        cols = [("Round", 50, "l"), ("Sites replied", 90, "c"), ("Accuracy", 80, "r"), ("Loss", 80, "r"),
                ("Wall time", 80, "r"), ("Provider", 90, "r"), ("Customer", 90, "r"), ("Total", 90, "r")]
        rows = [[str(p["round"]), "-" if p.get("asked") is None else f"{p.get('replied')} of {p.get('asked')}",
                 _num(p.get("global_acc"), ".4f"), _num(p.get("global_loss"), ".4f"),
                 "-" if p.get("wall_seconds") is None else f"{p['wall_seconds']:.1f} s",
                 _usd(p.get("provider_usd")), _usd(p.get("customer_usd")), _usd(p.get("total_usd"))]
                for p in runs[0]["per_round"]]
        return "Rounds", cols, rows
    cols = [("Run", 230, "l"), ("Rounds", 50, "r"), ("Cost basis", 70, "c"), ("Final acc.", 65, "r"),
            ("Resumes", 55, "r"), ("Dropped", 55, "r"), ("Wall time", 60, "r"), ("Provider", 60, "r"),
            ("Customer", 60, "r"), ("Total", 57, "r")]
    rows = []
    for r in runs:
        if "error" in r:
            rows.append([f"{r['run']} (could not read: {r['error']})"] + ["-"] * 9)
            continue
        rows.append([r["run"], str(r.get("rounds", 0)), r.get("cost_basis", "-"), _num(r.get("final_acc"), ".4f"),
                     str(r.get("resumes", 0)), str(r.get("nodes_dropped", 0)),
                     "-" if r.get("wall_seconds") is None else f"{r['wall_seconds']:.0f} s",
                     _usd(r.get("provider_usd")), _usd(r.get("customer_usd")), _usd(r.get("total_usd"))])
    return f"Runs ({len(runs)})", cols, rows


def _header(page: _Page, report: dict, key_id: str | None, first: bool) -> float:
    runs = report.get("runs", [])
    page.text(M, H - 46, "FEDFLEET  ROUND REPORT", 7.5, True, MUTED)
    title = runs[0]["run"] if len(runs) == 1 else f"{len(runs)} runs"
    page.text(M, H - 70, _fit(title, W - 2 * M - 180, 20), 20, False, INK)
    page.text(W - M, H - 46, f"generated {_utc(report.get('generated_unix'))}", 7.5, False, MUTED, "right")
    if key_id:
        page.text(W - M, H - 58, f"signed, Ed25519 key {key_id}", 7.5, False, MUTED, "right")
    page.line(M, H - 84, W - M, H - 84, RULE, 0.6)
    y = H - 110
    if not first:
        return y
    if len(runs) == 1 and "error" not in runs[0]:
        r = runs[0]
        facts = [("Rounds", str(r.get("rounds", 0))), ("Final accuracy", _num(r.get("final_acc"), ".4f")),
                 ("Resumes", str(r.get("resumes", 0))), ("Sites dropped", str(r.get("nodes_dropped", 0))),
                 ("Wall time", "-" if r.get("wall_seconds") is None else f"{r['wall_seconds']:.0f} s"),
                 ("Data up / down", f"{_mb(r.get('bytes_up'))} / {_mb(r.get('bytes_down'))}"),
                 ("Provider cost", _usd(r.get("provider_usd"))), ("Customer cost", _usd(r.get("customer_usd"))),
                 ("Total cost", _usd(r.get("total_usd"))), ("Cost basis", r.get("cost_basis", "-")),
                 ("Started", _utc(r.get("first_timestamp"), True)), ("Last round", _utc(r.get("last_timestamp"), True))]
        col_w = (W - 2 * M) / 6
        for i, (k, v) in enumerate(facts):
            x, yy = M + (i % 6) * col_w, y - (i // 6) * 44
            page.text(x, yy, k.upper(), 6.5, True, MUTED)
            page.text(x, yy - 17, _fit(v, col_w - 12, 12), 12, False, INK)
        y -= 2 * 44 + 22
    return y


def render_pdf(report: dict, key_id: str | None = None) -> bytes:
    title, cols, rows = _table_spec(report)
    scale = (W - 2 * M) / sum(w for _, w, _ in cols)
    cols = [(n, w * scale, a) for n, w, a in cols]
    note = _wrap(report.get("note", ""), W - 2 * M, 7.5)
    row_h, pages = 16, []
    i = 0
    while True:
        page = _Page()
        y = _header(page, report, key_id, first=not pages)
        page.text(M, y, title.upper(), 7.5, True, MUTED)
        y -= 20
        x = M
        for name, w, a in cols:
            _cell(page, x, w, a, y, name, 8, MUTED)
            x += w
        page.line(M, y - 6, W - M, y - 6, INK, 0.6)
        y -= row_h + 4
        floor = M + 14 + len(note) * 10 + 10
        while i < len(rows) and y - row_h > floor:
            x = M
            for (name, w, a), cell in zip(cols, rows[i]):
                _cell(page, x, w, a, y, _fit(cell, w - 12, 8.5), 8.5, INK)
                x += w
            page.line(M, y - 6, W - M, y - 6, RULE, 0.4)
            y -= row_h
            i += 1
        if not rows and not pages:
            page.text(M, y, "no rounds recorded", 8.5, False, MUTED)
        ny = M + 14 + (len(note) - 1) * 10
        for line in note:
            page.text(M, ny, line, 7, False, MUTED)
            ny -= 10
        pages.append(page)
        if i >= len(rows):
            break
    for n, page in enumerate(pages, 1):
        page.text(W - M, M - 18, f"{n} / {len(pages)}", 7, False, MUTED, "right")
        if key_id:
            page.text(M, M - 18, "verify: python scripts/verify_report.py report.json --pdf report.pdf", 7, False, MUTED)

    objs: list[bytes] = []
    kids = " ".join(f"{5 + 2 * k} 0 R" for k in range(len(pages)))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    for k, page in enumerate(pages):
        stream = "\n".join([f"{PAPER} rg 0 0 {W} {H} re f"] + page.ops).encode("latin-1")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {W} {H}] "
                    f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {6 + 2 * k} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for k, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{k} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
