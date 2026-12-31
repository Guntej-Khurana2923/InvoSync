"""GSTIN helpers. The 15th character of a GSTIN is a checksum, so a mistyped or invented number can be caught offline."""
import re
CH = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")

def check_char(first14: str) -> str:
    total = 0
    for i, c in enumerate(first14):
        p = CH.index(c) * (2 if i % 2 else 1)
        total += p // 36 + p % 36
    return CH[(36 - total % 36) % 36]

def is_valid(g: str) -> bool:
    return bool(g and GSTIN_RE.fullmatch(g)) and check_char(g[:14]) == g[14]

def make(first14: str) -> str:
    return first14 + check_char(first14)
