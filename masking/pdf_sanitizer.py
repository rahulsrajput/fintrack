"""
pdf_sanitizer.py

Applies PII redactions and numeric placeholder replacements to a *copy* of
the original PDF document.

The original document is never modified.  All changes are made to an
in-memory copy which is then saved to the temp/ directory for inspection.

Redaction strategy:
  - PII spans: proper PyMuPDF redact annotation + apply, so original text
    is permanently removed (not just painted over).
  - Numeric spans: redact the original number, then draw the placeholder
    text at the same location using a matching font size and alignment.
  - Image blocks: replaced with a solid fill rectangle if
    mask_images_and_logos is True.

Font fallback:
  - Placeholder text is inserted using the original span's font size.
  - If the placeholder is wider than the cell, we reduce the font size to
    fit (down to a minimum of 5 pt), then fall back to a fixed-width font.
"""

from __future__ import annotations

import copy
import pymupdf

from masking.pii_masker    import MaskTarget
from masking.numeric_masker import NumericOccurrence


# Colour constants (RGB, 0-1 range)
_BLACK      = (0.0, 0.0, 0.0)
_WHITE      = (1.0, 1.0, 1.0)
_DARK_GREY  = (0.2, 0.2, 0.2)
_PII_FILL   = (0.85, 0.85, 0.85)   # light grey fill for PII redactions
_IMG_FILL   = (0.95, 0.95, 0.95)   # near-white fill for image blocks

# Minimum font size when shrinking placeholder to fit cell width.
_MIN_FONT_SIZE = 5.0

# Built-in fallback font (monospace-like, always available in PyMuPDF).
_FALLBACK_FONT = "Courier"
_DEFAULT_FONT  = "Helvetica"


def build_sanitized_pdf(
    source_doc: pymupdf.Document,
    pii_targets: list[MaskTarget],
    numeric_occurrences: list[NumericOccurrence],
    config: dict,
) -> pymupdf.Document:
    """
    Create and return an in-memory sanitized copy of source_doc.

    Parameters
    ----------
    source_doc          : the original PDF (read-only from our perspective)
    pii_targets         : list of MaskTarget from pii_masker
    numeric_occurrences : list of NumericOccurrence from numeric_masker
    config              : parsed mask_config.json

    Returns
    -------
    A new pymupdf.Document containing the sanitized content.
    """
    # Work on an in-memory copy — source_doc is never touched.
    buf = source_doc.tobytes(garbage=4, deflate=True, encryption=pymupdf.PDF_ENCRYPT_NONE)
    doc = pymupdf.open("pdf", buf)

    # Strip PDF metadata so author/creator/producer are not transmitted.
    if config.get("masking", {}).get("remove_pdf_metadata", True):
        doc.set_metadata({})
        doc.del_xml_metadata()
        for name in list(doc.embfile_names()):
            doc.embfile_del(name)

    mask_images = config.get("masking", {}).get("mask_images_and_logos", True)

    # --- Step 1: Redact image blocks (logos, QR codes, photos) ---------------
    if mask_images:
        _redact_images(doc)

    # --- Step 2: Redact PII spans ---------------------------------------------
    _redact_pii(doc, pii_targets)

    # --- Step 3: Replace numeric spans with placeholders ----------------------
    _replace_numbers(doc, numeric_occurrences, config.get("masking", {}).get("visible_payroll", {}), config.get("masking", {}).get("plain_payroll", False))

    return doc


def save_sanitized_pdf(doc: pymupdf.Document, output_path: str) -> None:
    """Save the sanitized document to disk."""
    doc.save(output_path, garbage=4, deflate=True, clean=True)
    print(f"[pdf_sanitizer] Saved sanitized PDF to '{output_path}'.")


# ---------------------------------------------------------------------------
# Step 1 — image block redaction
# ---------------------------------------------------------------------------

def _redact_images(doc: pymupdf.Document) -> None:
    """
    Replace every image block on every page with a solid rectangle.
    Uses add_redact_annot so underlying image data is purged.
    """
    for page in doc:
        for info in page.get_image_info():
            page.add_redact_annot(pymupdf.Rect(info["bbox"]), fill=_IMG_FILL)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=0, text=0)


# ---------------------------------------------------------------------------
# Step 2 — PII redaction
# ---------------------------------------------------------------------------

def _redact_pii(doc: pymupdf.Document, targets: list[MaskTarget]) -> None:
    """
    Apply redact annotations for all PII targets, then apply them so the
    original text bytes are permanently removed.
    """
    # Group by page for efficiency.
    by_page: dict[int, list[MaskTarget]] = {}
    for t in targets:
        by_page.setdefault(t.page, []).append(t)

    for page_idx, page_targets in by_page.items():
        page = doc[page_idx]
        for target in page_targets:
            rect = pymupdf.Rect(target.bbox)
            # Expand slightly to cover any sub-pixel rendering.
            rect = rect + (0.05, 0.05, -0.05, -0.05)
            page.add_redact_annot(rect, fill=_PII_FILL)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=0)


# ---------------------------------------------------------------------------
# Step 3 — numeric placeholder insertion
# ---------------------------------------------------------------------------

def _replace_numbers(
    doc: pymupdf.Document,
    occurrences: list[NumericOccurrence],
    visible_payroll: dict[str, str] | None = None,
    plain_payroll: bool = False,
) -> None:
    """
    For each numeric occurrence:
      1. Redact all contributing span bboxes (removes original number text).
      2. Insert the placeholder string into the *first* contributing bbox
         (the leftmost span of the number), sized to fit.
    """
    # Group by page.
    by_page: dict[int, list[NumericOccurrence]] = {}
    for occ in occurrences:
        by_page.setdefault(occ.page, []).append(occ)

    for page_idx, page_occs in by_page.items():
        page = doc[page_idx]

        # Collect all bboxes to redact for this page (batch for performance).
        for occ in page_occs:
            for contrib in occ.span_contributions:
                rect = pymupdf.Rect(contrib["bbox"])
                rect = rect + (0.05, 0.05, -0.05, -0.05)
                page.add_redact_annot(rect, fill=_WHITE)

        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=0)

        # Now insert placeholder text into the first contributing bbox of each occ.
        for occ in page_occs:
            if not occ.span_contributions:
                continue
            first_contrib = occ.span_contributions[0]
            rect = pymupdf.Rect(first_contrib["bbox"])
            for contribution in occ.span_contributions[1:]:
                rect |= pymupdf.Rect(contribution["bbox"])
            amount=(visible_payroll or {}).get(occ.placeholder)
            # Visible payroll amounts must appear without a synthetic reference.
            _insert_placeholder(page, tuple(rect), amount if amount and plain_payroll else occ.placeholder + (" " + amount if amount else ""))


def _insert_placeholder(
    page: pymupdf.Page,
    bbox: tuple,
    placeholder: str,
) -> None:
    """
    Draw placeholder text inside the given bounding box.

    Tries to match the original font size; shrinks if the text is too wide.
    Uses right-alignment to match typical number column formatting.
    """
    rect = pymupdf.Rect(bbox)
    cell_width  = rect.width
    cell_height = rect.height

    # Estimate a sensible starting font size from the cell height.
    font_size = max(min(cell_height * 0.75, 10.0), _MIN_FONT_SIZE)

    # Try to fit the placeholder text within the cell width.
    font = _DEFAULT_FONT
    text_width = pymupdf.get_text_length(placeholder, fontname=font, fontsize=font_size)

    if text_width > cell_width and cell_width > 0:
        # Scale font size to fit.
        font_size = font_size * (cell_width / text_width) * 0.95
        # Retry with Courier (narrower characters) if still too wide.
        text_width = pymupdf.get_text_length(placeholder, fontname=_FALLBACK_FONT, fontsize=font_size)
        if text_width <= cell_width:
            font = _FALLBACK_FONT

    # Vertical centre of the cell.
    y_pos = rect.y0 + (cell_height + font_size) / 2 - 1.5

    # Right-align within cell.
    tw = pymupdf.get_text_length(placeholder, fontname=font, fontsize=font_size)
    x_pos = rect.x1 - tw - 1.0

    # Clamp to stay inside the cell.
    x_pos = max(x_pos, rect.x0)

    page.insert_text(
        point=(x_pos, y_pos),
        text=placeholder,
        fontname=font,
        fontsize=font_size,
        color=_DARK_GREY,
    )
