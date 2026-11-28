"""EA's placeholder text must never reach the player.

Objects nobody buys (puddles, ash piles...) have the literal word "DEBUG"
as their catalog name; it was shown on hover, spoken and sent to the phone
(2026-11-28). This is the last guard on every way out (speech, the phone,
the narrator's screen text): placeholder words are removed, and a text that
was only a placeholder becomes empty, so the caller's fallback is used.

Imports nothing from the mod, so any module can use it.
"""

from __future__ import annotations

import re


# Words EA leaves in unfinished strings. Matched as whole words, any case:
# "never display or announce the word debug" (the maintainer, 2026-11-28).
_WORDS = re.compile(r'\b(?:debug|placeholder)\b', re.IGNORECASE)
# A whole text (or one part of it) that is only a placeholder.
_WHOLE = re.compile(
    r'^(?:debug|placeholder|todo|missing\s*string)$'  # not none/temp: real text says them
    r'|^\*{2,}.*\*{2,}$'  # ***LOC KEY 0x0123ABCD***
    r'|^0x[0-9a-f]{6,16}$',  # a bare string key
    re.IGNORECASE,
)
# Parts of a spoken line: "DEBUG. Mop", "Name: DEBUG, 3 options".
_SEPARATOR = re.compile(r'(\s*[.,;:\n|]\s+|\s*\n\s*|\s+-\s+)')
_SPACES = re.compile(r'[ \t]{2,}')


def is_placeholder(text: str) -> bool:
    """The whole text is a placeholder (or empty)."""
    stripped = text.strip().strip('.:,;-').strip()
    return not stripped or bool(_WHOLE.match(stripped))


def clean(text: str) -> str:
    """text without placeholder parts or words; '' when nothing real is left."""
    if not text or not text.strip():
        return ''
    if is_placeholder(text):
        return ''
    if not _WORDS.search(text) and not any(
        is_placeholder(part) for part in _SEPARATOR.split(text)[::2] if part.strip()
    ):
        return text  # the usual case: nothing to remove
    parts = _SEPARATOR.split(text)
    kept: list[str] = []
    for index in range(0, len(parts), 2):
        part = _SPACES.sub(' ', _WORDS.sub('', parts[index])).strip(' -:')
        if not part or is_placeholder(part):
            continue
        if kept:
            kept.append(parts[index - 1])
        kept.append(part)
    return ''.join(kept).strip(' ,;:-|')


def clean_or(text: str, fallback: str) -> str:
    """clean(text), or the cleaned fallback when nothing real is left."""
    return clean(text) or clean(fallback)
