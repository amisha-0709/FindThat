"""PDF, DOCX and TXT ingestion (spec, Module B: file intelligence).

    from ingestion.documents import ingest_document, ingest_upload, ingest_folder
    items = ingest_document("notes/regression.pdf")          # -> list[Item]
    items = ingest_upload(uploaded.getvalue(), uploaded.name)  # Streamlit upload
    items, errors = ingest_folder("~/Documents")             # bulk import

Each document is split into chunks that remember where they came from (a page
for PDFs, a paragraph range for DOCX and text), so a result can point at the
relevant section as well as the file. All chunks of one file share a
`parent_id`, and ids are derived from the file's path, so indexing the same
file again replaces its chunks instead of duplicating them.

Scanned PDFs without a text layer are reported, not OCR'd; that is a later
addition. This module stores nothing in the index itself: the storage layer
indexes the returned items.

Preview what FindThat would index from the command line:

    python -m ingestion.documents demo_data/documents/
"""

from __future__ import annotations

import hashlib
import re
import sys
from datetime import datetime
from pathlib import Path

from storage.models import Item

SUPPORTED = {".pdf", ".docx", ".txt", ".md"}
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 150
MAX_FILE_BYTES = 50 * 1024 * 1024
UPLOAD_DIR = Path("data") / "files"


class UnsupportedDocument(ValueError):
    pass


def document_id(path: str | Path) -> str:
    """The parent_id shared by every chunk of the file at `path`."""
    key = str(Path(path).expanduser().resolve())
    return "doc_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def _clean(text: str) -> str:
    text = text.replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def split_text(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split on paragraph and sentence boundaries into chunks of about `size` chars.

    Consecutive chunks share about `overlap` characters, so a sentence cut at a
    chunk edge is still found whole in one of them.
    """
    text = _clean(text)
    if len(text) <= size:
        return [text] if text else []
    pieces = re.split(r"(?<=[.!?])\s+|\n\n", text)
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if current and len(current) + len(piece) + 1 > size:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            # Start the overlap at a word boundary.
            if tail and " " in tail:
                tail = tail[tail.index(" ") + 1:]
            current = f"{tail} {piece}".strip()
        else:
            current = f"{current} {piece}".strip()
        while len(current) > size * 1.5:  # one enormous sentence
            chunks.append(current[:size])
            current = current[size - overlap:]
    if current:
        chunks.append(current)
    return chunks


def _pdf_sections(path: Path) -> tuple[list[tuple[str, str]], str]:
    import pymupdf

    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # PyMuPDF raises its own error types
        raise UnsupportedDocument(f"{path.name}: can't open this PDF ({exc})") from exc
    with doc:
        if doc.needs_pass:
            raise UnsupportedDocument(f"{path.name}: the PDF is password-protected")
        title = ((doc.metadata or {}).get("title") or "").strip()
        sections = []
        for page_no, page in enumerate(doc, start=1):
            text = page.get_text("text")
            if text.strip():
                sections.append((f"page {page_no}", text))
        pages = doc.page_count
    description = f"PDF document, {pages} page{'s' if pages != 1 else ''}"
    if title:
        description += f" — {title}"
    return sections, description


def _docx_sections(path: Path) -> tuple[list[tuple[str, str]], str]:
    import docx
    from docx.opc.exceptions import PackageNotFoundError

    try:
        document = docx.Document(str(path))
    except (PackageNotFoundError, ValueError, KeyError) as exc:
        raise UnsupportedDocument(f"{path.name}: can't open this Word file ({exc})") from exc
    paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                paragraphs.append(" | ".join(cells))
    title = (document.core_properties.title or "").strip()
    description = f"Word document, {len(paragraphs)} paragraph{'s' if len(paragraphs) != 1 else ''}"
    if title:
        description += f" — {title}"
    return _group_paragraphs(paragraphs), description


def _decode(raw: bytes) -> str:
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    try:
        return raw.decode(encoding)
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _text_sections(path: Path) -> tuple[list[tuple[str, str]], str]:
    text = _decode(path.read_bytes())
    paragraphs = [p for p in re.split(r"\n\s*\n", _clean(text)) if p.strip()]
    kind = "Markdown document" if path.suffix.lower() == ".md" else "Text document"
    return _group_paragraphs(paragraphs), kind


def _group_paragraphs(paragraphs: list[str]) -> list[tuple[str, str]]:
    sections, buf, start = [], [], 1
    for i, para in enumerate(paragraphs, start=1):
        buf.append(para)
        if sum(len(p) for p in buf) >= CHUNK_CHARS:
            sections.append((_para_label(start, i), "\n\n".join(buf)))
            buf, start = [], i + 1
    if buf:
        sections.append((_para_label(start, len(paragraphs)), "\n\n".join(buf)))
    return sections


def _para_label(a: int, b: int) -> str:
    return f"paragraph {a}" if a == b else f"paragraphs {a}–{b}"


def is_supported(path: str | Path) -> bool:
    return Path(path).suffix.lower() in SUPPORTED


def ingest_document(path: str | Path, display_name: str | None = None,
                    timestamp: datetime | None = None) -> list[Item]:
    """Turn one PDF, DOCX, TXT or Markdown file into searchable chunk items.

    `timestamp` defaults to the file's last-modified time, so "the PDF I saved
    last week" matches by when the file was saved, not when it was indexed.
    Raises UnsupportedDocument for other formats, empty or scanned files.
    """
    path = Path(path).expanduser()
    name = display_name or path.name
    ext = path.suffix.lower() or Path(name).suffix.lower()
    if ext not in SUPPORTED:
        raise UnsupportedDocument(f"{name}: only PDF, DOCX, TXT and Markdown files are supported")
    if not path.is_file():
        raise UnsupportedDocument(f"{name}: file not found")
    size = path.stat().st_size
    if size == 0:
        raise UnsupportedDocument(f"{name}: the file is empty")
    if size > MAX_FILE_BYTES:
        raise UnsupportedDocument(f"{name}: larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")

    if ext == ".pdf":
        sections, description = _pdf_sections(path)
    elif ext == ".docx":
        sections, description = _docx_sections(path)
    else:
        sections, description = _text_sections(path)

    if not sections:
        raise UnsupportedDocument(
            f"{name}: no machine-readable text found (scanned documents aren't supported yet)"
        )

    parent = document_id(path)
    when = timestamp or datetime.fromtimestamp(path.stat().st_mtime)
    ts = when.isoformat(timespec="seconds")
    readable = Path(name).stem.replace("_", " ").replace("-", " ").strip() or name
    items: list[Item] = []
    for location, text in sections:
        for k, chunk in enumerate(split_text(text)):
            loc = location if k == 0 else f"{location} (part {k + 1})"
            items.append(Item(
                source_type="file",
                title=name,
                content=chunk,
                description=f"{description}. {readable}",
                tags=[ext.lstrip(".")],
                timestamp=ts,
                original_reference=str(path.resolve()),
                location=loc,
                parent_id=parent,
                id=f"{parent}_{len(items):04d}",
            ))
    return items


def _safe_name(filename: str) -> str:
    name = Path(filename.replace("\\", "/")).name  # drop any folders in the name
    name = re.sub(r"[^\w.\- ]+", "_", name).strip(" .")
    return name or "document"


def ingest_upload(data: bytes, filename: str, save_dir: str | Path = UPLOAD_DIR) -> list[Item]:
    """Index an uploaded file (e.g. from st.file_uploader).

    The file is kept in `save_dir` (data/files/, git-ignored) so the result's
    "open original" button has a file to open. Uploading a file with the same
    name again replaces the earlier copy and its chunks.
    """
    name = _safe_name(filename)
    if Path(name).suffix.lower() not in SUPPORTED:
        raise UnsupportedDocument(f"{filename}: only PDF, DOCX, TXT and Markdown files are supported")
    folder = Path(save_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    target.write_bytes(data)
    try:
        return ingest_document(target, display_name=name, timestamp=datetime.now())
    except UnsupportedDocument:
        target.unlink(missing_ok=True)
        raise


def ingest_folder(folder: str | Path, recursive: bool = True) -> tuple[list[Item], list[str]]:
    """Bulk import every supported document under `folder`.

    Returns (items, errors): one readable error per file that couldn't be read,
    so one bad file doesn't stop the rest. Hidden files and folders are skipped.
    """
    root = Path(folder).expanduser()
    paths = root.rglob("*") if recursive else root.glob("*")
    items: list[Item] = []
    errors: list[str] = []
    for path in sorted(paths):
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if not path.is_file() or not is_supported(path):
            continue
        try:
            items += ingest_document(path)
        except UnsupportedDocument as exc:
            errors.append(str(exc))
    return items, errors


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    for arg in argv:
        path = Path(arg).expanduser()
        if path.is_dir():
            items, errors = ingest_folder(path)
        else:
            try:
                items, errors = ingest_document(path), []
            except UnsupportedDocument as exc:
                items, errors = [], [str(exc)]
        files = {it.parent_id for it in items}
        print(f"{arg}: {len(files)} document(s), {len(items)} chunk(s)")
        for it in items[:8]:
            preview = it.content[:70].replace("\n", " ")
            print(f"  {it.title} · {it.location}: {preview}…")
        for err in errors:
            print(f"  skipped: {err}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
