"""A small text-only PDF of the round report (task 12.2), written with the standard library.

One or more A4 pages in Courier (a PDF base font, so nothing is embedded; fixed width keeps the columns): a title, the note,
then one line per run. Enough for an archived, printable copy; the signed JSON is the record.
"""
from __future__ import annotations

import time

PAGE_W, PAGE_H, MARGIN, SIZE, LEAD = 595, 842, 40, 8, 11


def _esc(s: str) -> str:
    s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(text: str, width: int) -> list[str]:
    out, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    return out + ([line] if line else [])


def report_lines(report: dict, key_id: str | None = None) -> list[str]:
    usd = lambda v: "-" if v is None else f"${v:.4f}"
    lines = ["FedFleet round report", ""]
    lines += _wrap(report.get("note", ""), 110)
    when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(report.get("generated_unix", 0)))
    lines += ["", f"generated {when}; container {report.get('container', '-')}"
              + (f"; signed, key {key_id} (see the .json beside this file)" if key_id else ""), ""]
    lines.append(f"{'run':34s} {'rounds':>6s} {'basis':>9s} {'final acc':>9s} {'resumes':>7s} "
                 f"{'dropped':>7s} {'wall s':>7s} {'provider':>9s} {'customer':>9s} {'total':>9s}")
    for r in report.get("runs", []):
        if "error" in r:
            lines.append(f"{r['run'][:34]:34s} could not read: {r['error']}")
            continue
        acc = "-" if r.get("final_acc") is None else f"{r['final_acc']:.4f}"
        wall = "-" if r.get("wall_seconds") is None else f"{r['wall_seconds']:.0f}"
        lines.append(f"{r['run'][:34]:34s} {r.get('rounds', 0):>6} {r.get('cost_basis', '-'):>9s} {acc:>9s} "
                     f"{r.get('resumes', 0):>7} {r.get('nodes_dropped', 0):>7} {wall:>7s} "
                     f"{usd(r.get('provider_usd')):>9s} {usd(r.get('customer_usd')):>9s} {usd(r.get('total_usd')):>9s}")
    return lines


def render_pdf(report: dict, key_id: str | None = None) -> bytes:
    lines = report_lines(report, key_id)
    per_page = (PAGE_H - 2 * MARGIN) // LEAD
    pages = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[]]
    objs: list[bytes] = []
    n_pages = len(pages)
    # 1 catalog, 2 pages, 3 font, then per page: page object and content stream
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    for i, page in enumerate(pages):
        text = [f"BT /F1 {SIZE} Tf {LEAD} TL {MARGIN} {PAGE_H - MARGIN} Td"]
        for j, line in enumerate(page):
            text.append(f"({_esc(line)}) Tj T*" if j else f"({_esc(line)}) Tj T*")
        text.append("ET")
        stream = "\n".join(text).encode("latin-1")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode())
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
