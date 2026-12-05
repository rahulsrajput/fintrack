"""
privacy_validator.py

Validates the ACTUAL saved sanitized PDF before any external API call.

Independently reads the sanitized file from disk (or the in-memory doc) —
does NOT trust the masker's own report of what it did.

Checks:
  1. All configured sensitive text values are absent.
  2. All original numeric values are absent (checked by looking for the
     original string, not by presence of placeholder digits).
  3. Known PII patterns (email, PAN, phone, long numbers) are absent.
  4. All expected placeholders appear in the sanitized document.
  5. Placeholder content is not confused with leaked original numbers.

Returns a ValidationReport with pass/fail details.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pymupdf


_EMAIL    = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", re.I)
_PHONE    = re.compile(r"(?<!\d)(?:\+91[-\s]?)?[6-9]\d{9}(?!\d)|(?<!\d)\d{10}(?!\d)")
_PAN      = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_BANK_ACC = re.compile(r"\b\d{9,18}\b")

# Pattern that matches placeholder IDs so we can strip them before checking
# for leaked original numbers.
_PLACEHOLDER = re.compile(r"\bV\d{3,}\b")


@dataclass
class ValidationReport:
    passed:   bool = True
    warnings: list[str] = field(default_factory=list)
    errors:   list[str] = field(default_factory=list)

    def fail(self, msg: str) -> None:
        self.passed = False
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def summary(self) -> str:
        lines = ["=== Privacy Validation Report ==="]
        lines.append(f"Result: {'PASSED ✓' if self.passed else 'FAILED ✗'}")
        if self.errors:
            lines.append("\nErrors (transmission blocked):")
            for e in self.errors:
                lines.append(f"  ✗ {e}")
        if self.warnings:
            lines.append("\nWarnings (review recommended):")
            for w in self.warnings:
                lines.append(f"  ⚠ {w}")
        if not self.errors and not self.warnings:
            lines.append("  No issues found.")
        return "\n".join(lines)


def validate_sanitized_pdf(
    sanitized_doc: pymupdf.Document,
    mapping: dict[str, str],
    config: dict,
    pii_targets_count: int,
) -> ValidationReport:
    """
    Independently validates the sanitized document.

    Parameters
    ----------
    sanitized_doc      : the in-memory sanitized document
    mapping            : {placeholder: original_value} — stays in RAM
    config             : parsed mask_config.json
    pii_targets_count  : number of PII regions the sanitizer attempted to mask
    """
    report = ValidationReport()

    full_text = _extract_all_text(sanitized_doc)

    # Strip placeholder tokens before searching for leaked numbers,
    # so "V001" doesn't trigger a false "digit 001 leaked" alarm.
    tokens = _PLACEHOLDER.findall(full_text)
    text_without_placeholders = _PLACEHOLDER.sub("", full_text)
    if re.search(r"\d", text_without_placeholders):
        report.fail("Unmasked original numeric text remains.")
    if set(tokens) - set(mapping):
        report.fail("Unexpected placeholder found.")
    if len(tokens) != len(set(tokens)):
        report.fail("Duplicate placeholder found.")
    if config.get("masking", {}).get("mask_images_and_logos", True):
        if any(page.get_image_info() for page in sanitized_doc):
            report.fail("Visible image content remains.")

    # --- Check 1: Configured sensitive text absent ---------------------------
    sensitive = config.get("sensitive_text", {})
    for category, values in sensitive.items():
        if category.startswith("_"):
            continue
        if not isinstance(values, list):
            continue
        for val in values:
            if val and val.lower() in full_text.lower():
                report.fail(f"Sensitive text still present [{category}].")

    # --- Check 2: Original numeric values absent -----------------------------
    # Only check values with ≥2 digits to avoid false positives on "0" or "5"
    # that may legitimately appear inside placeholder numbers.
    for placeholder, original in mapping.items():
        digit_count = len(re.sub(r"\D", "", original))
        if digit_count >= 2 and original in text_without_placeholders:
            report.fail(
                f"Original value for {placeholder} still present "
                f"in sanitized document."
            )

    # --- Check 3: Known PII patterns absent ----------------------------------
    if _EMAIL.search(full_text):
        report.fail("Email address found in sanitized document.")

    if _PAN.search(full_text):
        report.fail("PAN number found in sanitized document.")

    # Long numeric strings (bank account numbers)
    for m in _BANK_ACC.finditer(text_without_placeholders):
        # Ignore if the digits are part of a placeholder context
        digits = m.group()
        if len(re.sub(r"\D", "", digits)) >= 9:
            report.fail("Long numeric string (possible bank account) still present.")
            break

    if _PHONE.search(text_without_placeholders):
        report.fail("Possible phone number pattern found.")

    # --- Check 4: Expected placeholders are present --------------------------
    missing = [ph for ph in mapping if ph not in full_text]
    if missing:
        report.fail(
            f"{len(missing)} placeholder(s) not visible in sanitized text "
            f"(may be in redacted image regions): {missing[:5]}"
        )

    # --- Check 5: Mapping not accidentally embedded --------------------------
    for placeholder, original in mapping.items():
        if f'"{placeholder}": "{original}"' in full_text:
            report.fail("Placeholder mapping content found inside sanitized document!")

    # --- Check 6: Warn if zero PII targets ---------------------------------
    if pii_targets_count == 0:
        report.warn(
            "No PII targets detected. Verify mask_config.json field aliases and "
            "sensitive_text match your payslip's actual field labels and values."
        )

    return report


def _extract_all_text(doc: pymupdf.Document) -> str:
    return "\n".join(page.get_text("text") for page in doc)
