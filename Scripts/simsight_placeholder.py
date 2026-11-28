"""EA's placeholder text must never reach the player.

Objects nobody buys (puddles, ash piles...) have the literal word "DEBUG"
as their catalog name; it was shown on hover, spoken and sent to the phone
(2026-11-28). This is the last guard on every way out (speech, the phone,
the narrator's screen text): placeholder words are removed, and a text that
was only a placeholder becomes empty, so the caller's fallback is used.

Object names: tools/name_census.py lists, from the game files, every
string key that is a placeholder and a readable name for each object that
has one (simsight_placeholder_names); object_name() uses it, so the hover
tip, the scanner and the phone say "Small puddle", not EA's "** DEBUG **".

Imports nothing from the mod but its own data table, so any module can use it.
"""

from __future__ import annotations

import re
from typing import Any

from simsight_placeholder_names import FALLBACK_NAMES, PLACEHOLDER_NAME_KEYS


# Words EA leaves in unfinished strings. Matched as whole words, any case:
# "never display or announce the word debug" (the maintainer, 2026-11-28).
_WORDS = re.compile(r'\b(?:debug|placeholder)\b', re.IGNORECASE)
# A whole text (or one part of it) that is only a placeholder.
_WHOLE = re.compile(
    r'^(?:debug|placeholder|todo|missing\s*string)$'  # not none/temp: real text says them
    r'|placeholder\s+name$'  # 'dirtMoundGENdirt placeholder name'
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


def _readable(tuning_name: str) -> str:
    """'Puddle_Medium' -> 'Puddle medium' (last resort, when the table has none)."""
    name = re.sub(r'([a-z])([A-Z])', r'\1 \2', tuning_name.replace('_', ' ')).strip()
    name = re.sub(r'^(?:object|obj)\s+', '', name, flags=re.IGNORECASE)
    return name[:1].upper() + name[1:].lower() if name else ''


def is_placeholder_key(key: int) -> bool:
    return (int(key) & 0xFFFFFFFF) in PLACEHOLDER_NAME_KEYS


def table_name(obj: Any) -> str:
    """The census table's readable name for this object's tuning, or ''."""
    return FALLBACK_NAMES.get(int(getattr(obj, 'guid64', 0) or 0), '')


def fallback_name(obj: Any) -> str:
    """A readable English name for an object whose catalog name is a placeholder."""
    name = table_name(obj)
    if name:
        return name
    definition = getattr(obj, 'definition', None)
    return clean(_readable(str(getattr(definition, 'name', '') or type(obj).__name__)))


def _catalog_key(obj: Any) -> int:
    raw = getattr(obj, 'catalog_name', 0)
    try:
        return int(getattr(raw, 'hash', raw) or 0)
    except (TypeError, ValueError):
        return 0


def _has_custom_name(obj: Any) -> bool:
    try:
        return bool(obj.has_custom_name())
    except AttributeError:
        return False  # objects that cannot be renamed


def object_name(obj: Any) -> Any:
    """The object's localized name (EA's get_object_name), with a readable
    fallback when EA's is a placeholder; None when there is nothing to say."""
    from sims4.localization import LocalizationHelperTuning

    name = LocalizationHelperTuning.get_object_name(obj)
    # get_object_name wraps the name in a "{0.ObjectName}" string (its own
    # key, 0x04F918F8); the catalog name is the object's catalog_name, an int
    # key (checked in game 2026-11-28: a puddle's is 0xACCC0AD7, "** DEBUG **").
    if _has_custom_name(obj) or not is_placeholder_key(_catalog_key(obj)):
        return name
    fallback = fallback_name(obj)
    return LocalizationHelperTuning.get_raw_text(fallback) if fallback else None
