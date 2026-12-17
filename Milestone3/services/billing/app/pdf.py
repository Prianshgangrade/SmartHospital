"""Invoice PDF writer + local disk cache + optional Azure Blob Storage (STORAGE_CONNECTION_STRING / STORAGE_ACCOUNT_URL)."""
from __future__ import annotations

from typing import Any

from common import config
from common import logging as shlog

log = shlog.get_logger("billing.pdf")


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


def _blob_container_client():
    """Return an Azure Blob ContainerClient when STORAGE_CONNECTION_STRING or STORAGE_ACCOUNT_URL is configured."""
    conn_str = (config.get("STORAGE_CONNECTION_STRING") or "").strip()
    account_url = (config.get("STORAGE_ACCOUNT_URL") or "").strip()
    container = (config.get("INVOICE_CONTAINER") or "invoices").strip() or "invoices"
    if not conn_str and not account_url:
        return None
    from azure.storage.blob import BlobServiceClient

    if conn_str:
        svc = BlobServiceClient.from_connection_string(conn_str)
    else:
        from azure.identity import DefaultAzureCredential

        svc = BlobServiceClient(account_url=account_url, credential=DefaultAzureCredential())
    return svc.get_container_client(container)


def save_pdf(invoice_id: str, data: bytes, *, container_client: Any = None) -> str:
    """Persist invoice PDF locally and upload to Azure Blob Storage when configured."""
    blob_name = f"{invoice_id}.pdf"
    _path(invoice_id).write_bytes(data)
    cc = container_client if container_client is not None else _blob_container_client()
    if cc is not None:
        try:
            cc.create_container()
        except Exception:  # noqa: S110 - already exists or managed externally
            pass
        try:
            from azure.storage.blob import ContentSettings

            cc.upload_blob(
                name=blob_name,
                data=data,
                overwrite=True,
                content_settings=ContentSettings(content_type="application/pdf"),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("pdf.blob_upload_failed", error_code="STORAGE_ERROR", status=type(exc).__name__)
    return blob_name


def load_pdf(invoice_id: str, *, container_client: Any = None) -> bytes | None:
    """Load invoice PDF from local cache or download from Azure Blob Storage if absent locally."""
    p = _path(invoice_id)
    if p.exists():
        return p.read_bytes()
    cc = container_client if container_client is not None else _blob_container_client()
    if cc is None:
        return None
    try:
        blob = cc.get_blob_client(f"{invoice_id}.pdf")
        data = blob.download_blob().readall()
        p.write_bytes(data)
        return data
    except Exception:  # noqa: BLE001
        return None
