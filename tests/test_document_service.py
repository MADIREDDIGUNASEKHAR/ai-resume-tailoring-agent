"""Resume reading for .docx and .pdf (no network)."""
from docx import Document
from helpers import ORIGINAL, make_blank_pdf, make_text_pdf

from services.document_service import read_resume


def test_reads_text_pdf(tmp_path):
    path = tmp_path / "resume.pdf"
    path.write_bytes(make_text_pdf(ORIGINAL))
    assert read_resume(str(path)).splitlines() == [ln.strip() for ln in ORIGINAL.splitlines() if ln.strip()]


def test_blank_pdf_yields_no_text(tmp_path):
    path = tmp_path / "scan.pdf"
    path.write_bytes(make_blank_pdf())
    assert read_resume(str(path)) == ""


def test_docx_still_supported(tmp_path):
    doc = Document()
    for line in ORIGINAL.splitlines():
        doc.add_paragraph(line)
    path = tmp_path / "resume.docx"
    doc.save(path)
    assert read_resume(str(path)).startswith("Jane Doe\njane@example.com")
