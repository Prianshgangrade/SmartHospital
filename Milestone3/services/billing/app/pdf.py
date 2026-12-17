"""Tiny dependency-free invoice PDF writer + local storage (Blob later: STORAGE_ACCOUNT_URL / INVOICE_CONTAINER)."""
from __future__ import annotations

from common import config


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(lines: list[str]) -> bytes:
    content = ["BT", "/F1 11 Tf", "14 TL", "50 800 Td"]
    for ln in lines:
        content.append(f"({_esc(ln.encode('ascii', 'replace').decode())}) '")
    content.append("ET")
    stream = "\n".join(content).encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for o in offs:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def _path(invoice_id: str):
    return config.work_dir("invoices", f"{invoice_id}.pdf")


def save_pdf(invoice_id: str, data: bytes) -> str:
    _path(invoice_id).write_bytes(data)
    return f"{invoice_id}.pdf"


def load_pdf(invoice_id: str) -> bytes | None:
    p = _path(invoice_id)
    return p.read_bytes() if p.exists() else None
