from datetime import datetime
from pathlib import Path

import docx
import pymupdf
import pytest

from ingestion.documents import (
    UnsupportedDocument,
    document_id,
    ingest_document,
    ingest_folder,
    ingest_upload,
    split_text,
)

DEMO = Path(__file__).resolve().parent.parent / "demo_data" / "documents"


def make_pdf(path: Path, pages: list[str], title: str = "") -> Path:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_textbox(pymupdf.Rect(50, 50, 545, 790), text, fontsize=11)
    if title:
        doc.set_metadata({"title": title})
    doc.save(path)
    return path


def test_pdf_chunks_keep_their_page_number(tmp_path):
    pdf = make_pdf(tmp_path / "regression.pdf",
                   ["Intro to regression.", "", "Housing prices example."],
                   title="Regression notes")
    items = ingest_document(pdf)
    assert [i.location for i in items] == ["page 1", "page 3"]  # blank page skipped
    assert all(i.source_type == "file" for i in items)
    assert items[1].content == "Housing prices example."
    assert items[0].title == "regression.pdf"
    assert items[0].description == "PDF document, 3 pages — Regression notes. regression"
    assert items[0].tags == ["pdf"]
    assert items[0].original_reference == str(pdf.resolve())
    assert len({i.parent_id for i in items}) == 1


def test_docx_reads_paragraphs_and_tables(tmp_path):
    path = tmp_path / "hackathons.docx"
    d = docx.Document()
    d.add_paragraph("BuildAI Hackathon with a prize of 50,000.")
    table = d.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Deadline"
    table.rows[0].cells[1].text = "Friday"
    d.save(path)
    [item] = ingest_document(path)
    assert "BuildAI Hackathon" in item.content
    assert "Deadline | Friday" in item.content
    assert item.location == "paragraphs 1–2"
    assert item.description.startswith("Word document, 2 paragraphs")


def test_text_files_and_encodings(tmp_path):
    (tmp_path / "a.txt").write_bytes("Café notes\n\nsecond paragraph".encode("utf-16"))
    (tmp_path / "b.md").write_bytes("# Title\n\nPrize ₹50,000".encode("utf-8-sig"))
    (tmp_path / "c.txt").write_bytes("na\xefve latin-1".encode("latin-1"))
    a, = ingest_document(tmp_path / "a.txt")
    b, = ingest_document(tmp_path / "b.md")
    c, = ingest_document(tmp_path / "c.txt")
    assert a.content.startswith("Café notes")
    assert b.content.startswith("# Title") and "₹50,000" in b.content
    assert b.description.startswith("Markdown document")
    assert "naïve" in c.content


def test_timestamp_is_file_modified_time(tmp_path):
    path = tmp_path / "old.txt"
    path.write_text("old note")
    when = datetime(2026, 12, 10, 9, 30).timestamp()
    import os
    os.utime(path, (when, when))
    [item] = ingest_document(path)
    assert item.timestamp == "2026-12-10T09:30:00"


def test_long_documents_are_split_with_part_labels(tmp_path):
    sentence = "Agents plan, call tools and check their work. "
    path = tmp_path / "long.txt"
    path.write_text(sentence * 100)  # one ~4,700 character paragraph
    items = ingest_document(path)
    assert len(items) >= 4
    assert items[0].location == "paragraph 1"
    assert items[1].location == "paragraph 1 (part 2)"
    assert all(len(i.content) <= 1200 * 1.5 for i in items)


def test_split_text_overlaps_and_never_loses_text():
    text = " ".join(f"Sentence number {n} is here." for n in range(200))
    chunks = split_text(text, size=300, overlap=50)
    assert len(chunks) > 5
    for n in range(200):
        assert any(f"Sentence number {n} is here." in c for c in chunks)
    # One giant "sentence" with no breaks is still cut into bounded chunks.
    blob = split_text("x" * 5000, size=1000, overlap=100)
    assert all(len(c) <= 1500 for c in blob)
    assert split_text("   ") == []


def test_reindexing_the_same_file_gives_the_same_ids(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("first version")
    first = ingest_document(path)
    path.write_text("second version")
    second = ingest_document(path)
    assert [i.id for i in first] == [i.id for i in second]
    assert first[0].parent_id == document_id(path)
    other = tmp_path / "other.txt"
    other.write_text("first version")
    assert ingest_document(other)[0].id != first[0].id


@pytest.mark.parametrize("name, content, message", [
    ("photo.png", b"\x89PNG", "only PDF, DOCX, TXT"),
    ("empty.txt", b"", "empty"),
    ("broken.pdf", b"not really a pdf", "can't open this PDF"),
    ("broken.docx", b"not a zip", "can't open this Word file"),
])
def test_unsupported_and_broken_files_raise_a_readable_error(tmp_path, name, content, message):
    path = tmp_path / name
    path.write_bytes(content)
    with pytest.raises(UnsupportedDocument, match=message):
        ingest_document(path)


def test_scanned_pdf_without_text_is_reported(tmp_path):
    pdf = make_pdf(tmp_path / "scan.pdf", ["", ""])
    with pytest.raises(UnsupportedDocument, match="no machine-readable text"):
        ingest_document(pdf)


def test_upload_is_saved_so_the_original_can_be_opened(tmp_path):
    items = ingest_upload(b"Uploaded lecture notes", "../../etc/Lecture 3.txt", save_dir=tmp_path)
    saved = tmp_path / "Lecture 3.txt"
    assert saved.read_text() == "Uploaded lecture notes"
    assert items[0].original_reference == str(saved.resolve())
    assert items[0].title == "Lecture 3.txt"
    with pytest.raises(UnsupportedDocument):
        ingest_upload(b"", "empty.txt", save_dir=tmp_path)
    assert not (tmp_path / "empty.txt").exists()  # a failed upload leaves nothing behind


def test_folder_import_skips_hidden_and_reports_bad_files(tmp_path):
    (tmp_path / "a.txt").write_text("alpha")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.md").write_text("beta")
    (tmp_path / ".secret").mkdir()
    (tmp_path / ".secret" / "c.txt").write_text("hidden")
    (tmp_path / "bad.pdf").write_bytes(b"junk")
    (tmp_path / "image.png").write_bytes(b"junk")
    items, errors = ingest_folder(tmp_path)
    assert sorted(i.content for i in items) == ["alpha", "beta"]
    assert len(errors) == 1 and "bad.pdf" in errors[0]


def test_demo_documents_answer_the_spec_examples():
    items, errors = ingest_folder(DEMO)
    assert not errors
    text = {i.title: " ".join(x.content for x in items if x.title == i.title) for i in items}
    assert "housing" in text["regression_housing_example.pdf"].lower()
    assert "₹50,000" in text["hackathon_shortlist.docx"]
    assert "LangGraph" in text["agentic_workflows_reading_notes.txt"]
