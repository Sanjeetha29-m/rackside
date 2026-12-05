"""Text normalisation for Tamil / English / Tanglish speech.

Used by the engine for two safety checks:
  * provenance of spoken values (a value must actually appear in what the
    technician said), and
  * confirmation (an explicit affirmative after the read-back).
"""
from __future__ import annotations

import re
import unicodedata

# Spoken number words -> digits. Romanised Tamil, Tamil script and English.
NUMBER_WORDS: dict[str, str] = {
    # English
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
    "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18",
    "nineteen": "19", "twenty": "20",
    # Romanised Tamil (common spellings in transcripts)
    "onnu": "1", "ondru": "1", "rendu": "2", "irandu": "2", "moonu": "3", "munu": "3",
    "naalu": "4", "nalu": "4", "anju": "5", "aindhu": "5", "aaru": "6", "aru": "6",
    "ezhu": "7", "elu": "7", "yezhu": "7", "ettu": "8", "ombodhu": "9", "onbadhu": "9",
    "pathu": "10", "padhu": "10", "padinonnu": "11", "pathinonnu": "11",
    "panniradu": "12", "pannendu": "12", "pathimoonu": "13", "padhimoonu": "13",
    "pathinaalu": "14", "padhinaalu": "14", "pathinanju": "15", "padhinanju": "15",
    "pathinaaru": "16", "padhinaaru": "16", "pathinezhu": "17", "padhinezhu": "17",
    "pathinettu": "18", "padhinettu": "18", "pathombodhu": "19", "irupadhu": "20",
    "iruvathu": "20",
    # Tamil script
    "பூஜ்ஜியம்": "0", "ஒன்று": "1", "ஒன்னு": "1", "இரண்டு": "2", "ரெண்டு": "2",
    "மூன்று": "3", "மூணு": "3", "நான்கு": "4", "நாலு": "4", "ஐந்து": "5", "அஞ்சு": "5",
    "ஆறு": "6", "ஏழு": "7", "எட்டு": "8", "ஒன்பது": "9", "பத்து": "10",
    "பதினாறு": "16", "பதினான்கு": "14", "பதினைந்து": "15",
}

# Ordinal suffixes in Tanglish: "ezhaavadhu slot" (7th slot)
ORDINALS: dict[str, str] = {
    "onnaavadhu": "1", "rendaavadhu": "2", "moonaavadhu": "3", "naalaavadhu": "4",
    "anjaavadhu": "5", "aaraavadhu": "6", "ezhaavadhu": "7", "ettaavadhu": "8",
    "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5",
    "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9", "tenth": "10",
}

AFFIRMATIVE = {
    "yes", "yeah", "yep", "ok", "okay", "sure", "proceed", "confirm", "confirmed",
    "aama", "aamaa", "aamam", "amam", "seri", "sari", "pannu", "pannunga", "podu",
    "podunga", "go", "ஆமா", "ஆமாம்", "சரி", "பண்ணு", "பண்ணுங்க", "போடு",
}
NEGATIVE = {
    "no", "nope", "illa", "illai", "vendaam", "vendam", "venam", "wait", "stop",
    "cancel", "hold", "இல்லை", "இல்ல", "வேண்டாம்", "வேணாம்", "நிறுத்து",
}


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text or "").lower()
    return [t for t in re.split(r"[^\w஀-௿]+", text) if t]


def to_digits(text: str) -> str:
    """Tokenise and replace spoken numbers with digits."""
    out = []
    for tok in _tokens(text):
        out.append(NUMBER_WORDS.get(tok) or ORDINALS.get(tok) or tok)
    return " ".join(out)


def canon(value: str) -> str:
    """Canonical form of an identifier: lowercase alphanumerics, numbers as digits."""
    return re.sub(r"[^0-9a-z஀-௿]", "", to_digits(str(value)))


def spoken_contains(transcript: str, value: str) -> bool:
    """True if `value` (e.g. 'B-16') was actually said in `transcript`."""
    v = canon(value)
    if not v:
        return False
    said = spoken_aliases(transcript)
    t = canon(said)
    if v in t:
        return True
    # Allow a spoken separator between letter prefix and number: "B dash 16"
    t2 = canon(re.sub(r"\b(dash|hyphen|slash)\b", " ", to_digits(said)))
    return v in t2


# What technicians say for a unit name, mapped to how the CMDB writes it ("power supply B" is PSU-B).
UNIT_ALIASES = [
    (r"\bpower\s*supply(\s*unit)?\b", "psu"),
    (r"\bp\s*\.?\s*s\s*\.?\s*u\b", "psu"),
    (r"பவர்\s*சப்ளை", "psu"),
]


def spoken_aliases(text: str) -> str:
    out = str(text)
    for pattern, repl in UNIT_ALIASES:
        out = re.sub(pattern, repl, out, flags=re.I)
    return out


def classify_confirmation(text: str) -> str:
    """'yes', 'no' or 'unclear'. A negative anywhere wins over an affirmative."""
    toks = set(_tokens(text))
    phrase = " ".join(_tokens(text))
    if toks & NEGATIVE:
        return "no"
    if toks & AFFIRMATIVE or "go ahead" in phrase:
        return "yes"
    return "unclear"
