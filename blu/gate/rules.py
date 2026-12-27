"""Rule-based checks: the first, cheapest step of gate 2 (plan v1 section 3.1).

clean(text) -> (text as Blu may see it, notes). Control characters and invisible characters are removed (zero-width,
bidirectional overrides, tag characters), the text is put in NFKC form, and words that mix Latin with look-alike
letters from other scripts are noted. Bengali script is kept as it is: it has joiners of its own (ZWJ/ZWNJ inside
Bengali words are meaningful), so those are kept between Bengali letters only.
"""

import re
import unicodedata

BENGALI = re.compile(r"[ঀ-৿]")
INVISIBLE = re.compile("[​‎‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f­]")
JOINER = re.compile("(?<![ঀ-৿])[‌‍]|[‌‍](?![ঀ-৿])")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
LATIN = re.compile(r"[A-Za-z]")
LOOKALIKE = re.compile(r"[Ѐ-ӿͰ-Ͽ]")        # Cyrillic and Greek letters that pass for Latin


def is_bangla(text: str) -> bool:
    """Any Bengali letter at all: such text always goes to the 2B review (decided 30 Oct)."""
    return bool(BENGALI.search(text))


def clean(text: str, limit: int = 20000) -> tuple[str, list[str]]:
    notes = []
    if INVISIBLE.search(text) or JOINER.search(text):
        notes.append("invisible characters removed")
        text = JOINER.sub("", INVISIBLE.sub("", text))
    if CONTROL.search(text):
        notes.append("control characters removed")
        text = CONTROL.sub(" ", text)
    normal = unicodedata.normalize("NFKC", text)
    if normal != text:
        notes.append("normalised (NFKC)")
        text = normal
    for word in text.split():
        if LATIN.search(word) and LOOKALIKE.search(word):
            notes.append(f"look-alike letters in a word: {word[:40]}")
            break
    if len(text) > limit:
        notes.append(f"cut to {limit} characters")
        text = text[:limit]
    return text, notes
