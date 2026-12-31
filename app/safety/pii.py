"""PII detection and masking (Indian banking identifiers).

`mask(text)` replaces every match with a typed placeholder such as `[PAN]` or `[PHONE]`. It runs
on the question before anything else sees it, on every prompt sent to an LLM, on every trace
preview and error, on audit log fields, and on answers (where `keep_last4=True` leaves the last 4
characters of account, card and phone numbers, the way bank statements do).

Detected (rule-based, no model):
    EMAIL        name@domain.tld
    PAN          ABCDE1234F (5 letters, 4 digits, 1 letter; 4th letter is the holder type)
    AADHAAR      12 digits, first digit 2-9, optionally grouped 4-4-4
    CARD         13 to 19 digits, optionally grouped, that pass the Luhn check (one that fails it
                 is still masked, as ACCOUNT, rather than split into smaller matches)
    PHONE        Indian numbers: +91 / 0 prefix, or a bare 10-digit mobile starting 6-9
    ACCOUNT      a/c or account followed by 6-18 digits; a bank-style id of 2-6 capital letters
                 followed by 9-18 digits (TRNG010000000001); any other bare run of 9-18 digits
    UPI          name@bank handles (VPA)
    IFSC is not masked: it identifies a branch, not a person.

Already-masked values from the database (XXXXX8020X, XXXX XXXX 6925) are left as they are.
Circular reference numbers (RBI/2026-27/45, DOR.CRE.REC.12/21.04.048/2026-27), amounts
(Rs 10,00,000), dates and percentages are not touched: the scan over the whole corpus that the
README reports found no match in any chunk of the 127 RBI documents.
Names and addresses are not detected (that needs an NER model); the SQL tool already keeps the
name and address columns away from roles that may not see them.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field

# order matters: earlier patterns win where matches overlap
_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("UPI", re.compile(r"\b[A-Za-z0-9._-]{2,}@(?:ok)?[a-z]{2,15}\b(?![.\w])")),
    ("PAN", re.compile(r"\b[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]\b")),
    ("CARD", re.compile(r"(?<![\w/.-])(?:\d[ -]?){12,18}\d(?![\w/.-])")),
    ("AADHAAR", re.compile(r"(?<![\w/.-])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\w/.-])")),
    ("PHONE", re.compile(r"(?<![\w/.-])(?:(?:\+91|0091)[ -]?\d{5}[ -]?\d{5}|0\d{2,4}[ -]\d{6,8}|[6-9]\d{4}[ -]?\d{5})(?![\w/.-])")),
    ("ACCOUNT", re.compile(r"(?i:\b(?:a/c|acct|account)(?:\s*(?:no\.?|number|#))?\s*[:#-]?\s*)(\d{6,18})\b")),
    ("ACCOUNT", re.compile(r"\b[A-Z]{2,6}\d{9,18}\b")),
    ("ACCOUNT", re.compile(r"(?<![\w/.,-])\d{9,18}(?![\w/.,-])")),
]
KEEP_LAST4 = {"ACCOUNT", "CARD", "PHONE"}


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


@dataclass
class Found:
    kind: str
    start: int
    end: int
    value: str


@dataclass
class MaskResult:
    text: str
    found: list = field(default_factory=list)   # [(kind, start, end)] in the original text

    @property
    def kinds(self) -> dict:
        out: dict = {}
        for k, *_ in self.found:
            out[k] = out.get(k, 0) + 1
        return out


def find(text: str) -> list[Found]:
    if not text:
        return []
    taken: list[Found] = []

    def free(a, b):
        return all(b <= f.start or a >= f.end for f in taken)

    for kind, rx in _PATTERNS:
        for m in rx.finditer(text):
            a, b = (m.start(1), m.end(1)) if m.groups() else (m.start(), m.end())
            val = text[a:b]
            if not free(a, b):
                continue
            digits = re.sub(r"\D", "", val)
            if kind == "CARD" and not (13 <= len(digits) <= 19 and _luhn(digits)):
                kind_here = "ACCOUNT"  # a long number that isn't a card: still masked, as a number
            else:
                kind_here = kind
            if kind == "AADHAAR" and len(digits) != 12:
                continue
            if kind == "UPI" and "." in val.split("@", 1)[1]:
                continue
            taken.append(Found(kind_here, a, b, val))
    return sorted(taken, key=lambda f: f.start)


def _placeholder(f: Found, keep_last4: bool) -> str:
    if keep_last4 and f.kind in KEEP_LAST4:
        tail = re.sub(r"\W", "", f.value)[-4:]
        return f"[{f.kind} ending {tail}]"
    return f"[{f.kind}]"


def mask(text, keep_last4: bool = False) -> str:
    return mask_detail(text, keep_last4).text if isinstance(text, str) else text


def mask_detail(text: str, keep_last4: bool = False) -> MaskResult:
    if not isinstance(text, str) or not text:
        return MaskResult(text or "", [])
    found = find(text)
    if not found:
        return MaskResult(text, [])
    out, pos = [], 0
    for f in found:
        out.append(text[pos:f.start])
        out.append(_placeholder(f, keep_last4))
        pos = f.end
    out.append(text[pos:])
    return MaskResult("".join(out), [(f.kind, f.start, f.end) for f in found])


def mask_obj(obj, keep_last4: bool = False):
    """Mask every string inside a JSON-like structure (dicts, lists, tuples)."""
    if isinstance(obj, str):
        return mask(obj, keep_last4)
    if isinstance(obj, dict):
        return {k: mask_obj(v, keep_last4) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(mask_obj(v, keep_last4) for v in obj)
    return obj
