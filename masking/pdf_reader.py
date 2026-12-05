"""
pdf_reader.py

Opens a PDF, verifies it is text-based (not scanned), and extracts
per-page text spans with their bounding boxes.

Each span is a dict:
    {
        "page":    int,           # 0-based page index
        "text":    str,           # original span text
        "bbox":    (x0,y0,x1,y1),# in PDF points
        "block":   int,           # block index within page
        "line":    int,           # line index within block
        "span":    int,           # span index within line
        "font":    str,
        "size":    float,
        "flags":   int,
    }
"""

from __future__ import annotations

import pymupdf


# Minimum fraction of characters that must be extractable text for the
# document to be considered text-based (not a scanned image PDF).
TEXT_COVERAGE_THRESHOLD = 0.05


class UnsupportedDocumentError(Exception):
    """Raised when the PDF cannot be processed (e.g. scanned-only)."""


def open_pdf(path: str, password: str | None = None) -> pymupdf.Document:
    """Open a PDF document, optionally authenticating with a password."""
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise ValueError(f"Cannot open PDF '{path}': {exc}") from exc

    if doc.is_encrypted:
        if password is None:
            raise ValueError("PDF is password-protected. Provide a password.")
        if not doc.authenticate(password):
            raise ValueError("Incorrect PDF password.")

    return doc


def _page_has_text(page: pymupdf.Page) -> bool:
    """Return True if the page contains a meaningful amount of extractable text."""
    text = page.get_text("text")
    return len(text.strip()) > 10


def check_text_based(doc: pymupdf.Document) -> None:
    """
    Raise UnsupportedDocumentError if the document appears to be
    entirely scanned (image-only) or contains no extractable text.
    """
    pages_with_text = sum(1 for page in doc if _page_has_text(page))
    total = len(doc)

    if total == 0:
        raise UnsupportedDocumentError("PDF contains no pages.")

    if pages_with_text < total:
        raise UnsupportedDocumentError(
            "PDF appears to be a scanned image document with no extractable text. "
            "OCR is not supported at this stage."
        )

    # Warn about mixed documents (some image-only pages) but continue.
    if pages_with_text < total:
        image_pages = total - pages_with_text
        print(
            f"[WARNING] {image_pages} of {total} page(s) have no extractable text "
            "and may contain sensitive image content. Review the sanitized preview carefully."
        )


def extract_spans(doc: pymupdf.Document) -> list[dict]:
    """
    Extract all text spans from every page, preserving coordinates.

    Returns a flat list of span dicts ordered by (page, block, line, span).
    """
    all_spans: list[dict] = []

    for page_idx, page in enumerate(doc):
        # get_text("rawdict") gives us character-level detail including spans.
        raw = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)

        for block_idx, block in enumerate(raw.get("blocks", [])):
            if block.get("type") != 0:
                # type 1 = image block — skip text extraction
                continue
            for line_idx, line in enumerate(block.get("lines", [])):
                for span_idx, span in enumerate(line.get("spans", [])):
                    # PyMuPDF ≥1.25 rawdict: text is in "chars" list of dicts,
                    # each with key "c". Earlier versions used a "text" string.
                    if "text" in span:
                        text = span["text"]
                    else:
                        # Reconstruct text from character list.
                        text = "".join(ch["c"] for ch in span.get("chars", []))

                    all_spans.append(
                        {
                            "page":  page_idx,
                            "text":  text,
                            "bbox":  tuple(span["bbox"]),
                            "block": block_idx,
                            "line":  line_idx,
                            "span":  span_idx,
                            "font":  span.get("font", ""),
                            "size":  span.get("size", 10.0),
                            "flags": span.get("flags", 0),
                            "chars": span.get("chars", []),
                        }
                    )

    return all_spans


def load_pdf(path: str, password: str | None = None) -> tuple[pymupdf.Document, list[dict]]:
    """
    Convenience function: open + validate + extract spans.

    Returns (doc, spans).
    """
    doc = open_pdf(path, password)
    check_text_based(doc)
    spans = extract_spans(doc)
    print(f"[pdf_reader] Loaded '{path}': {len(doc)} page(s), {len(spans)} span(s).")
    return doc, spans
