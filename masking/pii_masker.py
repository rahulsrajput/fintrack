"""
pii_masker.py

Identifies text spans containing personal identifiable information (PII).

Returns a list of MaskTarget objects — each describes a span bbox that
should be permanently redacted before numeric placeholder insertion.

This module does NOT modify the PDF; it only decides *what* to redact.

Design
------
Field-label matching uses spatial proximity rather than same-block/same-line
grouping. Labels and their values are often in separate blocks (e.g., the
label "Employee Name" is in block 3, the value "John Smith" is in block 4).
We detect the value by finding the span that is:
  - on the same horizontal band (y-centres overlap within a tolerance), AND
  - to the right of the label span, AND
  - close enough in X to be plausibly the same row.

This avoids accidentally masking salary table columns that share the same
page row as a PII label.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field


# ---------------------------------------------------------------------------
# Compiled regex patterns
# ---------------------------------------------------------------------------

_EMAIL    = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", re.I)
_PHONE    = re.compile(r"(?<!\d)(?:\+91[-\s]?)?[6-9]\d{9}(?!\d)|(?<!\d)\d{10}(?!\d)")
_PAN      = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_AADHAAR  = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")   # 12-digit Aadhaar (may have spaces)
_UAN      = re.compile(r"\b\d{12}\b")                   # 12-digit UAN (also catches Aadhaar)
_IFSC     = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")
_BANK_ACC = re.compile(r"\b\d{9,18}\b")                 # bank account numbers
_ALPHANUM = re.compile(r"\b[A-Z]{2,4}[-/]?\d{4,10}\b") # employee/PF/ESI IDs
_URL      = re.compile(r"https?://\S+|www\.\S+", re.I)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class MaskTarget:
    page:   int
    bbox:   tuple[float, float, float, float]
    reason: str   # human-readable label for audit
    text:   str   # original text (audit only — never log in production)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def find_pii_targets(spans: list[dict], config: dict) -> list[MaskTarget]:
    """
    Scan all spans and return a list of MaskTargets for PII regions.

    Parameters
    ----------
    spans  : flat list of span dicts from pdf_reader.extract_spans()
    config : parsed mask_config.json
    """
    targets: list[MaskTarget] = []

    regex_cfg    = config.get("regex_patterns", {})
    aliases_cfg  = config.get("field_aliases", {})
    sensitive    = config.get("sensitive_text", {})

    # Layer 1: configured exact sensitive text (names, company, etc.)
    _apply_sensitive_text(spans, sensitive, targets)

    # Layer 2: regex-based PII detection
    _apply_regex_patterns(spans, regex_cfg, targets)

    # Layer 3: field-alias based value masking (spatial proximity)
    options = config.get("masking", {})
    if options.get("automatic_field_value_masking", False):
        _apply_field_alias_masks(spans, aliases_cfg, targets)
    if options.get("mask_amount_in_words", True):
        _apply_amount_words(spans, aliases_cfg.get("net_pay_in_words", []), targets)

    # Deduplicate by bbox (multiple layers may flag the same span)
    seen: set[tuple] = set()
    unique: list[MaskTarget] = []
    for t in targets:
        key = (t.page, tuple(round(x, 1) for x in t.bbox))
        if key not in seen:
            seen.add(key)
            unique.append(t)

    return unique


# ---------------------------------------------------------------------------
# Layer 1 — exact sensitive text
# ---------------------------------------------------------------------------

def _apply_sensitive_text(
    spans: list[dict],
    sensitive: dict,
    targets: list[MaskTarget],
) -> None:
    """Redact whole configured values, including text split across PDF spans."""
    values = [v for category, entries in sensitive.items()
              if not category.startswith("_") and isinstance(entries, list)
              for v in entries if isinstance(v, str) and v.strip()]
    targets.extend(configured_targets(spans, values))


# A comma, decimal point, slash, hyphen or email/ID separator between
# word characters belongs to that value, not to the surrounding text.
_VALUE_JOINERS = ",./-−+@%–‑"
_TOKEN = re.compile(r"V\d{3,}")


def whole_value_matches(text, value):
    """Case-insensitive literal matches with complete-value boundaries.

    Whitespace may vary (including line wrapping); punctuation and digits
    must match literally. E.g. 80 does not match 180, 80.00, 70,80 or A-80.
    """
    value = value.strip()
    if not value:
        return
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(p) for p in value.split()) + r"(?!\w)"
    numeric = bool(re.fullmatch(r"[+\-−]?[\d,.]+", value))
    for match in re.finditer(pattern, text, re.I):
        start, end = match.span()
        if (start >= 2 and text[start-1] in _VALUE_JOINERS
                and (text[start-2].isalnum() or text[start-2] == "_")):
            continue
        if (end + 1 < len(text) and text[end] in _VALUE_JOINERS
                and (text[end+1].isalnum() or text[end+1] == "_")):
            continue
        if numeric and ((start and text[start-1] in "+-−.")
                        or (end < len(text) and text[end] == "%")):
            continue
        yield match


def configured_targets(spans, values, *, ignore_placeholders=False):
    """Match once against joined PDF text and map back to character boxes.

    Joining spans before matching prevents a font change inside a number
    from turning part of that number into an apparent standalone value.
    Lines in the same PDF block may form one wrapped configured phrase.
    Never use PDF search_for: it also returns embedded substrings.
    """
    from collections import defaultdict
    blocks = defaultdict(list)
    for span in spans:
        blocks[(span["page"], span.get("block", 0))].append(span)
    targets = []
    values = tuple(dict.fromkeys(v.strip() for v in values if isinstance(v, str) and v.strip()))
    if not values:
        return targets
    for group in blocks.values():
        text = ""
        ranges = []
        previous = None
        for span in sorted(group, key=lambda s: (s.get("line", 0), s.get("span", 0))):
            if previous is not None:
                new_line = span.get("line", 0) != previous.get("line", 0)
                gap = span["bbox"][0] - previous["bbox"][2]
                if (new_line or gap > 1.5) and not text.endswith(" "):
                    text += " "
            start = len(text)
            text += span["text"]
            ranges.append((start, len(text), span))
            previous = span
        if ignore_placeholders:
            text = _TOKEN.sub(lambda m: " " * len(m.group()), text)
        for value in values:
            for match in whole_value_matches(text, value):
                for start, end, span in ranges:
                    lo, hi = max(start, match.start()), min(end, match.end())
                    if lo < hi and span["text"][lo-start:hi-start].strip():
                        _target_range(span, lo-start, hi-start, "sensitive_text", targets)
    return targets


def _target_range(span, start, end, reason, targets):
    chars = span.get("chars", [])[start:end]
    if chars:
        boxes = [c["bbox"] for c in chars]
        bbox = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))
    else:
        bbox = tuple(span["bbox"])
    targets.append(MaskTarget(span["page"], bbox, reason, span["text"][start:end]))


def _apply_amount_words(spans, aliases, targets):
    # Only redact text that contains number words, not arbitrary nearby fields.
    words = re.compile(r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|lakh|lakhs|crore|crores|million|billion)\b", re.I)
    allowed = re.compile(r"^(?:[\s,.-]*(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|lakh|lakhs|lac|lacs|crore|crores|million|billion|and|only|rupee|rupees|paise|paisa|inr|point|rs)\b)+[\s,.-]*$", re.I)
    for span in spans:
        text = span["text"]
        for alias in aliases:
            m = re.match(r"^\s*" + re.escape(alias) + r"\s*[:.-]?\s*", text, re.I)
            if not m:
                continue
            tail = text[m.end():].strip()
            if tail and words.search(tail) and allowed.fullmatch(tail):
                _target_range(span, m.end(), len(text), "amount_in_words", targets)
            elif not tail:
                for candidate in spans:
                    if candidate["page"] != span["page"]: continue
                    b, c = span["bbox"], candidate["bbox"]
                    if c[0] >= b[2] - 1 and abs((b[1]+b[3]-c[1]-c[3])/2) <= 6:
                        value = candidate["text"].strip()
                        if words.search(value) and allowed.fullmatch(value):
                            _target_range(candidate, 0, len(candidate["text"]), "amount_in_words", targets)
            break


# ---------------------------------------------------------------------------
# Layer 2 — regex patterns
# ---------------------------------------------------------------------------

def _apply_regex_patterns(
    spans: list[dict],
    regex_cfg: dict,
    targets: list[MaskTarget],
) -> None:
    patterns = {"email": _EMAIL, "pan": _PAN, "ifsc": _IFSC, "urls": _URL,
                "alphanumeric_ids": _ALPHANUM, "aadhaar": _AADHAAR,
                "phone": _PHONE, "bank_account": _BANK_ACC}
    for span in spans:
        for name, pattern in patterns.items():
            if not regex_cfg.get(name, False): continue
            for match in pattern.finditer(span["text"]):
                _target_range(span, match.start(), match.end(), "PAN" if name == "pan" else name, targets)


# ---------------------------------------------------------------------------
# Layer 3 — field-alias value masking (spatial proximity)
# ---------------------------------------------------------------------------

# How many PDF points above/below a label's y-centre we look for its value span.
_Y_BAND_TOLERANCE = 6.0

# Maximum horizontal distance (points) from the right edge of the label to
# the left edge of the value. Beyond this, the span is probably a salary column.
_MAX_X_GAP = 300.0


def _apply_field_alias_masks(
    spans: list[dict],
    aliases_cfg: dict,
    targets: list[MaskTarget],
) -> None:
    """
    For each field category in field_aliases, find label spans that match
    any configured alias. Then find value span(s) on the same horizontal
    row and mask them.

    Uses spatial proximity (y-band + x-direction) instead of block/line
    grouping because labels and values often live in different PDF blocks.
    """
    # Build a flat mapping: lowercase alias → category name
    alias_map: dict[str, str] = {}
    for category, alias_list in aliases_cfg.items():
        if category.startswith("_"):
            continue
        if isinstance(alias_list, list):
            for alias in alias_list:
                alias_map[alias.strip().rstrip(".:").strip().lower()] = category

    if not alias_map:
        return

    # Group spans by page for spatial search.
    page_spans: dict[int, list[dict]] = {}
    for span in spans:
        page_spans.setdefault(span["page"], []).append(span)

    already_targeted: set[tuple] = {(t.page, tuple(round(x,1) for x in t.bbox)) for t in targets}

    for span in spans:
        label_text = span["text"].strip()
        # Strip trailing colon/period for matching.
        label_clean = label_text.rstrip(".:").strip().lower()

        category = alias_map.get(label_clean)
        if category is None:
            continue

        # Found a label span. Now find its value span(s) on the same row.
        label_bbox = span["bbox"]
        label_y_centre = (label_bbox[1] + label_bbox[3]) / 2
        label_x_right  = label_bbox[2]
        label_page     = span["page"]

        value_spans = _find_value_spans(
            candidates=page_spans.get(label_page, []),
            label_y_centre=label_y_centre,
            label_x_right=label_x_right,
        )

        for vs in value_spans:
            bbox_key = (vs["page"], tuple(round(x,1) for x in vs["bbox"]))
            if bbox_key in already_targeted:
                continue
            if vs["text"].strip() in ("", label_text) or vs["text"].strip().rstrip(".:").lower() in alias_map:
                continue
            targets.append(
                MaskTarget(vs["page"], tuple(vs["bbox"]), f"field_value:{category}", vs["text"])
            )
            already_targeted.add(bbox_key)


def _find_value_spans(
    candidates: list[dict],
    label_y_centre: float,
    label_x_right:  float,
) -> list[dict]:
    """
    Return spans that are:
      - on the same horizontal band as the label (y-centres within tolerance)
      - to the right of the label's right edge
      - within MAX_X_GAP horizontal distance
    Sorted left-to-right; we return only the first non-empty one to avoid
    consuming adjacent salary table columns.
    """
    matches = []
    for span in candidates:
        bbox = span["bbox"]
        span_y_centre = (bbox[1] + bbox[3]) / 2
        span_x_left   = bbox[0]

        if abs(span_y_centre - label_y_centre) > _Y_BAND_TOLERANCE:
            continue
        if span_x_left <= label_x_right:
            continue
        gap = span_x_left - label_x_right
        if gap > _MAX_X_GAP:
            continue
        if not span["text"].strip():
            continue
        matches.append((span_x_left, span))

    matches.sort(key=lambda t: t[0])

    # Return only the first value span (immediately to the right).
    # This prevents spilling into unrelated salary columns.
    if matches:
        return [matches[0][1]]
    return []
