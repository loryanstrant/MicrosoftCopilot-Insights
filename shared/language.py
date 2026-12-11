"""What language a brief was written in, and whether the scoring is proven in it.

The Brief score is a judgement made against a framework written, worked through
and checked in English (``docs/brief-quality.md``). Nothing in it has been
calibrated in any other language. A brief written in Japanese sent to the judge
anyway would still come back with a number out of ten, a weakest lever and a
coaching tip — all of them a guess wearing a measurement's clothes, and the
person would be told to write better English by something that cannot read what
they wrote. So a brief in a language the scoring has not been proven in is
**not scored at all, and says so**, rather than scored badly.

Two signals decide, in this order, and both are measured:

1. **The writing system the person actually typed in.** A brief whose letters
   are mostly kana, hangul, Thai or Greek was not written in English, and the
   script is a property of the text itself rather than of anybody's settings.
2. **``locale`` on the message** — the Copilot client's own display language,
   which is the only language-ish thing collected (:mod:`api.surfaces`). It is a
   setting and not the wording, so it is read only when the script says nothing,
   which is every Latin-script language.

When neither says anything, the brief is analysed. "We do not know" must never
harden into "not English": a tenant whose clients send no locale would otherwise
lose its coaching entirely, and a gate that is always on is a gate nobody can
tell from a fault.

**What this deliberately does not do is guess from the words.** A function-word
detector ("le", "der", "een", "и") would catch French typed on an English
client — and would also catch an English brief about a French supplier, a
German product name or a Dutch colleague. The house rule is measured, not
invented (``AGENTS.md``), so the hole is left open and written down instead:
a Latin-script language typed on an ``en`` client is still judged. That is a
known gap in ``CHANGELOG.md``, not a silent one.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from functools import lru_cache

#: The ``conversation_analysis.status`` value for a brief the scoring has not
#: been proven in. Deliberately its own word rather than ``failed``: nothing
#: went wrong, nothing is owed, and the next run will not "try again". It is
#: modelled on ``throttled`` in Run history for the same reason — a state that
#: reads as a fault sends somebody hunting for one.
NOT_VALIDATED_STATUS = "language_not_validated"

#: The languages the brief-quality framework has been written and checked in.
#: Widening this is a calibration exercise and not a config setting: whoever
#: adds a language has to have checked the judge's output in it first. The gate
#: re-examines every row it held back when this changes, so a widened set does
#: not need a forced re-run (see ``worker.analysis._plan``).
VALIDATED_LANGUAGES = frozenset({"en"})

#: How the language was decided. Stored alongside it, because "Japanese,
#: measured from the characters" and "Japanese, because the client was set to
#: Japanese" are different claims and the screen says which one it is.
BASIS_SCRIPT = "script"
BASIS_LOCALE = "locale"
BASIS_NOTHING = "nothing"

#: Language tag → the language's name in English. The Microsoft 365 display
#: languages; a tag that is not here keeps the tag as its name, which is still
#: more use than "Other".
#:
#: This lives here rather than in :mod:`api.surfaces` because both the Where
#: it's used page and the coaching gate name a language, and two tables holding
#: one meaning is how a product ends up calling the same tag two things.
LANGUAGE_NAMES: dict[str, str] = {
    "ar": "Arabic",
    "bg": "Bulgarian",
    "bn": "Bengali",
    "ca": "Catalan",
    "cs": "Czech",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "en": "English",
    "es": "Spanish",
    "et": "Estonian",
    "eu": "Basque",
    "fa": "Persian",
    "fi": "Finnish",
    "fr": "French",
    "gl": "Galician",
    "gu": "Gujarati",
    "he": "Hebrew",
    "hi": "Hindi",
    "hr": "Croatian",
    "hu": "Hungarian",
    "hy": "Armenian",
    "id": "Indonesian",
    "it": "Italian",
    "ja": "Japanese",
    "ka": "Georgian",
    "kk": "Kazakh",
    "km": "Khmer",
    "kn": "Kannada",
    "ko": "Korean",
    "lo": "Lao",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "ml": "Malayalam",
    "ms": "Malay",
    "my": "Burmese",
    "nb": "Norwegian",
    "nl": "Dutch",
    "nn": "Norwegian",
    "no": "Norwegian",
    "pa": "Punjabi",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "si": "Sinhala",
    "sk": "Slovak",
    "sl": "Slovenian",
    "sr": "Serbian",
    "sv": "Swedish",
    "ta": "Tamil",
    "te": "Telugu",
    "th": "Thai",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "ur": "Urdu",
    "vi": "Vietnamese",
    "zh": "Chinese",
}


def primary_subtag(tag: str) -> str:
    """The language part of a tag, lower-cased: ``zh-TW`` and ``zh_TW`` → ``zh``.

    Both separators are accepted because both arrive. BCP 47 uses the hyphen and
    that is what Graph returns, but the POSIX form with an underscore turns up in
    client settings and in anything that has been through a system locale on the
    way, and ``zh_TW`` split on the hyphen alone stays ``zh_tw`` — which is in no
    table, so the language would go unnamed and, worse, unrecognised as proven.
    """
    return tag.strip().lower().replace("_", "-").split("-")[0]


def language_name(tag: str) -> str:
    """``en-gb`` → ``English``. An unlisted tag keeps itself as its name."""
    return LANGUAGE_NAMES.get(primary_subtag(tag), tag)


#: Writing system → the language it means, or ``None`` when several languages
#: share it and the characters alone cannot name one.
#:
#: Either way a brief written in one of these is not English, which is the only
#: question the gate asks; naming the language is a courtesy for the sentence on
#: screen, so a script used by several languages names none of them rather than
#: picking the biggest. Cyrillic is Russian, Ukrainian, Bulgarian, Serbian and
#: more; Arabic script carries Persian and Urdu; Devanagari carries Hindi,
#: Marathi and Nepali. Guessing one of those would be inventing a measurement.
_SCRIPT_LANGUAGE: dict[str, str | None] = {
    "HIRAGANA": "ja",
    "KATAKANA": "ja",
    "HANGUL": "ko",
    # unicodedata names a Han character "CJK UNIFIED IDEOGRAPH-4E00". Japanese
    # mixes Han with kana, which is checked first, so Han on its own is read as
    # Chinese; a Japanese brief written entirely in kanji would be named
    # Chinese, and would still be held back from scoring, which is the part
    # that matters.
    "CJK": "zh",
    "THAI": "th",
    "HEBREW": "he",
    "GREEK": "el",
    "ARMENIAN": "hy",
    "GEORGIAN": "ka",
    "KHMER": "km",
    "LAO": "lo",
    "MYANMAR": "my",
    "SINHALA": "si",
    "TAMIL": "ta",
    "TELUGU": "te",
    "KANNADA": "kn",
    "MALAYALAM": "ml",
    "GUJARATI": "gu",
    "GURMUKHI": "pa",
    "BENGALI": "bn",
    "ARABIC": None,
    "CYRILLIC": None,
    "DEVANAGARI": None,
    "ETHIOPIC": None,
}

#: Enough of a brief to tell what it was written in. A majority measure over the
#: opening 2,000 letters says the same thing as one over 6,000, and this runs
#: over every candidate of every run.
MAX_SCAN_LETTERS = 2000


@lru_cache(maxsize=4096)
def _script_of(ch: str) -> str | None:
    """The writing system one character belongs to, from the Unicode database.

    ``unicodedata.name`` is the source of truth rather than a hand-typed table
    of code-point ranges: the ranges move when Unicode grows, and a table
    nobody maintains is a table that is wrong. Cached because a brief is mostly
    the same few dozen characters over and over.
    """
    try:
        return unicodedata.name(ch).split(" ", 1)[0]
    except ValueError:  # unnamed character
        return None


def _script_counts(texts: Iterable[str]) -> dict[str, int]:
    """How many letters of each writing system the texts hold."""
    counts: dict[str, int] = {}
    budget = MAX_SCAN_LETTERS
    for text in texts:
        for ch in text:
            if not ch.isalpha():
                continue
            script = _script_of(ch)
            if script is not None:
                counts[script] = counts.get(script, 0) + 1
            budget -= 1
            if budget <= 0:
                return counts
    return counts


def read_language(
    texts: Iterable[str], *, locale: str | None = None
) -> tuple[str | None, str]:
    """What a brief was written in, and how that was decided.

    Returns the primary language tag — or ``None`` for a writing system several
    languages share — and one of :data:`BASIS_SCRIPT`, :data:`BASIS_LOCALE` or
    :data:`BASIS_NOTHING`. The basis is returned rather than folded away because
    :func:`is_validated` treats "nothing to go on" as analysable and a decisive
    unnameable answer as not, and a caller that only had the language could not
    tell those two apart.
    """
    counts = _script_counts(texts)
    latin = counts.get("LATIN", 0)
    other = {s: n for s, n in counts.items() if s in _SCRIPT_LANGUAGE}
    if other and sum(other.values()) > latin:
        # Japanese mixes kana with Han and with Latin product names, so any kana
        # at all settles it; otherwise the most-used script wins, alphabetically
        # on a tie so the answer does not depend on dictionary order.
        if "HIRAGANA" in other or "KATAKANA" in other:
            script = "HIRAGANA"
        else:
            script = max(sorted(other), key=lambda s: other[s])
        return _SCRIPT_LANGUAGE[script], BASIS_SCRIPT
    primary = primary_subtag(locale or "")
    if primary.isalpha():
        return primary, BASIS_LOCALE
    return None, BASIS_NOTHING


def is_validated(language: str | None, basis: str | None) -> bool:
    """Whether the Brief score has been proven in what this was written in.

    * Nothing to go on → **yes**, analyse it. Most briefs are English and
      withholding coaching on a missing client setting would be a worse answer
      than judging one that turns out not to be.
    * A decisive answer we cannot name (Cyrillic, Arabic script) → **no**. The
      characters prove it is not English, which is all the gate needs.
    * Anything else → whether its primary subtag is in
      :data:`VALIDATED_LANGUAGES`.
    """
    if basis == BASIS_NOTHING:
        return True
    if language is None:
        return False
    return primary_subtag(language) in VALIDATED_LANGUAGES
