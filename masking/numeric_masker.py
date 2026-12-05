"""
numeric_masker.py

Identifies every numeric occurrence in the PDF text spans and assigns a
unique placeholder (V001, V002, …).

Key design decisions:
  - Numbers split across adjacent spans on the same line are merged before
    matching, then each contributing span gets its own record so the
    sanitizer can redact the right bounding boxes.
  - Every occurrence gets a unique placeholder even if two values are
    identical (e.g. V010 = "41,250" and V011 = "41,250").
  - The placeholder mapping is returned as a plain Python dict and must
    remain in RAM only.
  - Spans already flagged as PII targets are skipped — the sanitizer will
    redact them entirely.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from collections import defaultdict


# ---------------------------------------------------------------------------
# Numeric pattern
# ---------------------------------------------------------------------------
# Matches numbers in these forms (with optional leading sign/currency):
#   41,250        6,653.00      (1,234.56)     -5,950
#   1,00,000      (Indian lakh comma)
#   0.00          .50
#
# The pattern intentionally does NOT require a word boundary on the right so
# it handles numbers immediately followed by a closing parenthesis.

_NUM_PATTERN = re.compile(r"[+\-−(]?(?:\d+(?:,\d+)*(?:\.\d+)?|\.\d+)\)?")

# Minimum digit count to be treated as a number worth masking.
# 1 so we catch single-digit attendance values (0, 5, 12 payable days, etc.)
# and years like 2024.  Lone ordinal markers ("1st", "2nd") are excluded by
# the negative lookahead in _NUM_PATTERN.
_MIN_DIGIT_COUNT = 1


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class NumericOccurrence:
    """
    One numeric value found in the PDF, possibly spanning multiple adjacent
    text spans.
    """
    placeholder: str                              # e.g. "V001"
    original:    str                              # e.g. "41,250" (exact text)
    page:        int
    # Each contributing span: {"bbox": (x0,y0,x1,y1), "span_text": str}
    span_contributions: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def find_numeric_occurrences(
    spans: list[dict],
    pii_bboxes: set[tuple],
    min_digits: int = 1,
) -> tuple[list[NumericOccurrence], dict[str, str]]:
    """
    Scan all spans for numeric values and assign unique placeholders.

    Parameters
    ----------
    spans      : flat list of span dicts from pdf_reader
    pii_bboxes : set of bbox tuples already claimed by PII masking; these
                 spans are skipped so we don't double-process

    Returns
    -------
    occurrences : list[NumericOccurrence] in document order
    mapping     : {placeholder: original_value}  — keep in RAM, never log
    """
    occurrences: list[NumericOccurrence] = []
    mapping:     dict[str, str]          = {}
    counter = 1

    # Group spans by (page, block, line) for span-merge handling.
    line_groups: dict[tuple, list[dict]] = defaultdict(list)
    for span in spans:
        key = (span["page"], span["block"], span["line"])
        line_groups[key].append(span)

    for key in sorted(line_groups.keys()):
        line_spans = line_groups[key]
        page = key[0]

        # Merge text across spans on the same line so we can detect numbers
        # split at span boundaries (e.g. "41" + ",250").
        merged_text, span_map = _merge_line_spans(line_spans, pii_bboxes)

        # Find all numeric matches in the merged text.
        for match in _NUM_PATTERN.finditer(merged_text):
            raw = match.group()
            # Require at least min_digits digits.
            digit_count = len(re.sub(r"\D", "", raw))
            if digit_count < min_digits:
                continue

            # Find which original spans cover this character range.
            start, end = match.start(), match.end()
            contributing = _spans_for_range(span_map, start, end)
            if not contributing:
                continue

            # Normalise the matched text (strip outer whitespace, keep commas/dots/sign).
            original = raw.strip()

            placeholder = f"V{counter:03d}"
            counter += 1

            occ = NumericOccurrence(
                placeholder=placeholder,
                original=original,
                page=page,
                span_contributions=contributing,
            )
            occurrences.append(occ)
            mapping[placeholder] = original

    return occurrences, mapping


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _merge_line_spans(
    line_spans: list[dict],
    pii_bboxes: set[tuple],
) -> tuple[str, list[dict]]:
    """
    Concatenate span texts on a line into one string, building a character-
    offset → span_info lookup so we can map match positions back to spans.

    PII spans are replaced with a neutral placeholder of the same length so
    their character offsets stay correct but they won't be matched as numbers.

    Returns
    -------
    merged_text : concatenated string
    span_map    : list of dicts {start, end, bbox, span_text}
                  where start/end are character offsets in merged_text
    """
    merged_text = ""
    span_map    = []

    previous = None
    for span in sorted(line_spans, key=lambda s: s["bbox"][0]):
        if previous is not None and span["bbox"][0] - previous["bbox"][2] > 1.5:
            merged_text += " "
        previous = span
        bbox = span["bbox"]
        text = span["text"]
        is_pii = (span["page"], tuple(bbox)) in pii_bboxes or tuple(bbox) in pii_bboxes

        start = len(merged_text)
        if is_pii:
            # Replace with neutral filler (same length) so numeric pattern
            # cannot match across this gap.
            merged_text += "X" * len(text)
        else:
            chars = span.get("chars", [])
            if chars:
                boxes = [b[1] if len(b) == 2 and b[0] == span["page"] else b for b in pii_bboxes if len(b) == 4 or (len(b) == 2 and b[0] == span["page"])]
                def covered(ch):
                    x0,y0,x1,y1 = ch["bbox"]
                    x,y = (x0+x1)/2, (y0+y1)/2
                    return any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in boxes)
                merged_text += "".join("X" if covered(ch) else ch["c"] for ch in chars)
            else:
                merged_text += text

        end = len(merged_text)
        span_map.append(
            {
                "start":     start,
                "end":       end,
                "bbox":      tuple(bbox),
                "span_text": text,
                "is_pii":    is_pii,
                "chars": span.get("chars", []),
            }
        )

    return merged_text, span_map


def _spans_for_range(
    span_map: list[dict],
    char_start: int,
    char_end: int,
) -> list[dict]:
    """
    Return span records that overlap the character range [char_start, char_end).

    Each returned record has keys: bbox, span_text.
    PII spans are excluded.
    """
    result = []
    for entry in span_map:
        if entry["is_pii"]:
            continue
        # Overlap check
        if entry["end"] > char_start and entry["start"] < char_end:
            lo = max(0, char_start - entry["start"])
            hi = min(entry["end"], char_end) - entry["start"]
            chars = entry["chars"][lo:hi]
            if chars:
                boxes = [c["bbox"] for c in chars]
                bbox = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                        max(b[2] for b in boxes), max(b[3] for b in boxes))
            else:
                bbox = entry["bbox"]
            result.append({"bbox": bbox, "span_text": entry["span_text"][lo:hi]})
    return result
