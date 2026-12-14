"""Document upload validation and text extraction (PDF, DOCX, TXT, Markdown, CSV, Code)."""

from __future__ import annotations

import re
from pathlib import Path

import docx
import fitz  # PyMuPDF
import pdfplumber
from PIL import Image

from app.core.exceptions import FileProcessingError

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}

ALLOWED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".json",
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".html",
    ".css",
    ".yaml",
    ".yml",
    *IMAGE_EXTENSIONS,
}

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._\- ]+")
MAX_EXTRACTED_CHARS = 500_000


def sanitize_filename(filename: str) -> str:
    """Produce a safe basename without path traversal characters."""
    raw = (filename or "document.txt").replace("\\", "/").split("/")[-1]
    base = Path(raw).name.lstrip(".")
    cleaned = _SAFE_NAME_RE.sub("_", base).strip()
    if not cleaned or cleaned in {".", ".."}:
        return "document.txt"
    return cleaned


def validate_upload(filename: str, size_bytes: int, max_bytes: int) -> str:
    """Validate extension, filename safety, and byte budget before saving/parsing."""
    if "\x00" in (filename or ""):
        raise FileProcessingError("Invalid filename.")
    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise FileProcessingError(
            f"Unsupported file type '{ext or 'unknown'}'. Supported types: {allowed}."
        )
    if size_bytes <= 0:
        raise FileProcessingError("Uploaded file is empty.")
    if size_bytes > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise FileProcessingError(
            f"File exceeds the {limit_mb} MB upload limit.",
            status_code=413,
        )
    return safe_name


def extract_text_from_file(path: Path) -> str:
    """Extract readable text from documents or inspect validated image dimensions cleanly."""
    ext = path.suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        try:
            with Image.open(path) as img:
                w, h = img.size
                fmt = img.format or ext.lstrip(".").upper()
            return f"[Uploaded image attachment: {path.name} ({fmt}, {w}x{h})]"
        except Exception as exc:
            raise FileProcessingError(f"Unable to read uploaded image file: {exc}") from exc
    if ext == ".pdf":
        text = _extract_pdf(path)
    elif ext == ".docx":
        text = _extract_docx(path)
    else:
        raw = path.read_bytes()
        if b"\x00" in raw[:4096]:
            raise FileProcessingError("Uploaded text file appears to be binary.")
        text = raw.decode("utf-8", errors="replace")

    normalized = text.replace("\r\n", "\n").strip()
    if not normalized:
        raise FileProcessingError("No readable text could be extracted from the uploaded file.")
    if len(normalized) > MAX_EXTRACTED_CHARS:
        return normalized[:MAX_EXTRACTED_CHARS] + "\n\n[Truncated for prompt safety]"
    return normalized


def _extract_docx(path: Path) -> str:
    """Extract paragraphs and tables from a DOCX file cleanly."""
    try:
        document = docx.Document(str(path))
    except Exception as exc:
        raise FileProcessingError(f"Unable to parse DOCX file: {exc}") from exc

    blocks: list[str] = []
    for para in document.paragraphs:
        txt = (para.text or "").strip()
        if txt:
            blocks.append(txt)
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                blocks.append(" | ".join(cells))
    return "\n\n".join(blocks)


def _extract_pdf(path: Path) -> str:
    """Try PyMuPDF first for speed, falling back to pdfplumber if empty."""
    chunks: list[str] = []
    try:
        with fitz.open(path) as doc:
            for idx, page in enumerate(doc, start=1):
                page_text = (page.get_text("text") or "").strip()
                if page_text:
                    chunks.append(f"--- Page {idx} ---\n{page_text}")
    except Exception:
        chunks = []

    if chunks:
        return "\n\n".join(chunks)

    try:
        with pdfplumber.open(path) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                page_text = (page.extract_text() or "").strip()
                if page_text:
                    chunks.append(f"--- Page {idx} ---\n{page_text}")
    except Exception as exc:
        raise FileProcessingError(f"Unable to parse PDF file: {exc}") from exc

    return "\n\n".join(chunks)
