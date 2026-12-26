# -*- coding: utf-8 -*-
# resources/lib/czech_sort.py
from __future__ import unicode_literals
import builtins
import functools
import unicodedata

def sorted(strings):
    """Return a list of strings sorted using Czech/Slovak collation."""
    return builtins.sorted(strings, key=key)

nfkd = functools.partial(unicodedata.normalize, "NFKD")
HACEK = nfkd("č")[-1]

def key(string):
    subkeys = [], [], [], []
    add_alphabet = subkeys[0].append
    add_diacritic = subkeys[1].append
    add_case = subkeys[2].append
    add_punctuation = subkeys[3].append
    skip = 0
    normal = nfkd(string).rstrip()
    diacritics = []
    for i, char in enumerate(normal):
        if skip > 0:
            skip -= 1
            continue
        category = get_category(char)
        cat0, cat1 = category
        if cat0 == "L":
            char_lower = char.lower()
            if char_lower in DECOMPOSING_EXTRAS:
                char_lower, _extra_diacritics = DECOMPOSING_EXTRAS[char_lower]
                diacritics.extend(_extra_diacritics)
            for nxt in normal[i + 1:]:
                if nxt == HACEK and char_lower in ("c", "r", "s", "z"):
                    skip += 1
                    char_lower = char_lower + "x"
                elif char_lower == "c" and nxt.lower() == "h":
                    skip += 1
                    char_lower = "hx"
                    break
                elif nxt in DIACRITICS_MAP:
                    skip += 1
                    diacritics.extend(DIACRITICS_MAP[nxt])
                elif unicodedata.category(char)[0] == "M":
                    skip += 1
                    diacritics.append((POS_UNKNOWN, SH_UNKNOWN))
                else:
                    break
            add_alphabet((1, char_lower))
            if diacritics:
                add_diacritic(make_diacritics_key(diacritics))
            else:
                add_diacritic(())
            add_case(cat1 in ("u", "t"))
            add_punctuation((0,))
            diacritics = []
        elif cat0 == "Z":
            counts = {"Zp": 0, "Zl": 0, "Zs": 0}
            counts[category] = 1
            for nxt in normal[i + 1:]:
                next_cat = get_category(nxt)
                if next_cat[0] == "Z":
                    counts[next_cat] += 1
                    skip += 1
                else:
                    break
            add_alphabet((0, -counts["Zp"], -counts["Zl"], -counts["Zs"]))
            add_diacritic(())
            add_case(False)
            add_punctuation((0,))
        elif char in DIACRITICS_BEFORE_MAP:
            diacritics.extend(DIACRITICS_BEFORE_MAP[char])
        elif char in DIACRITICS_MAP:
            diacritics.extend(DIACRITICS_MAP[char])
        elif char in PUNCTUATION_MAP:
            add_punctuation(PUNCTUATION_MAP[char])
        elif cat0 == "P":
            add_punctuation((3,))
        elif cat0 == "N":
            add_alphabet((2, int(unicodedata.numeric(char, 0)) * 100))
            add_diacritic(())
            add_case(False)
            add_punctuation((0,))
        elif cat0 == "S":
            add_punctuation((3,))
        elif cat0 == "C":
            pass
        elif cat0 == "M":
            diacritics.append((POS_FRONT, SH_UNKNOWN))
        else:
            raise ValueError("Unknown Unicode category")
    if diacritics:
        add_diacritic(make_diacritics_key(diacritics))
        diacritics = []
    return tuple(tuple(k) for k in subkeys) + (normal, string)

def make_diacritics_key(diacritics):
    positions, shapes = zip(*diacritics)
    positions = tuple(builtins.sorted(positions))
    shapes = tuple(builtins.sorted(shapes))
    return positions, shapes

def get_category(c):
    return CATEGORY_CORRECTIONS.get(c, unicodedata.category(c))

CATEGORY_CORRECTIONS = {"\n": "Zl"}

POS_ABOVE, POS_BELOW, POS_BEHIND, POS_FRONT, POS_IN, POS_UNKNOWN = range(6)
(
    SH_DOT, SH_ACUTE, SH_HORIZONTAL, SH_VERTICAL, SH_GRAVE, SH_CIRCUMFLEX,
    SH_HACEK, SH_TILDE, SH_BREVE, SH_INV_BREVE, SH_HOOK, SH_RING,
    SH_UNKNOWN,
) = range(13)

DIACRITICS_MAP = {
    "'": [(POS_BEHIND, SH_VERTICAL)],
    "\N{PRIME}": [(POS_BEHIND, SH_VERTICAL)],
    "\N{APOSTROPHE}": [(POS_BEHIND, SH_VERTICAL)],
    "\N{COMBINING DOT ABOVE}": [(POS_ABOVE, SH_DOT)],
    "\N{COMBINING ACUTE ACCENT}": [(POS_ABOVE, SH_ACUTE)],
    "\N{COMBINING MACRON}": [(POS_ABOVE, SH_HORIZONTAL)],
    "\N{COMBINING GRAVE ACCENT}": [(POS_ABOVE, SH_GRAVE)],
    "\N{COMBINING CIRCUMFLEX ACCENT}": [(POS_ABOVE, SH_CIRCUMFLEX)],
    "\N{COMBINING CARON}": [(POS_ABOVE, SH_HACEK)],
    "\N{COMBINING TILDE}": [(POS_ABOVE, SH_TILDE)],
    "\N{COMBINING BREVE}": [(POS_ABOVE, SH_BREVE)],
    "\N{COMBINING INVERTED BREVE}": [(POS_ABOVE, SH_INV_BREVE)],
    "\N{COMBINING HOOK ABOVE}": [(POS_ABOVE, SH_HOOK)],
    "\N{COMBINING RING ABOVE}": [(POS_ABOVE, SH_RING)],
    "\N{COMBINING DOUBLE ACUTE ACCENT}": [(POS_ABOVE, SH_ACUTE)] * 2,
    "\N{COMBINING DOUBLE GRAVE ACCENT}": [(POS_ABOVE, SH_GRAVE)] * 2,
    "\N{COMBINING DIAERESIS}": [(POS_ABOVE, SH_DOT)] * 2,
    "\N{COMBINING OGONEK}": [(POS_BELOW, SH_HOOK)],
}

DIACRITICS_BEFORE_MAP = {
    "'": [(POS_FRONT, SH_VERTICAL)],
    "\N{PRIME}": [(POS_FRONT, SH_VERTICAL)],
    "\N{APOSTROPHE}": [(POS_FRONT, SH_VERTICAL)],
    "\N{DEGREE SIGN}": [(POS_FRONT, SH_RING)],
}

DECOMPOSING_EXTRAS = {
    "ł": ("l", [(POS_IN, SH_GRAVE)]),
    "ø": ("o", [(POS_IN, SH_GRAVE)]),
    "ľ": ("l", [(POS_ABOVE, SH_HACEK)]),
    "ĺ": ("l", [(POS_ABOVE, SH_ACUTE)]),
    "ŕ": ("r", [(POS_ABOVE, SH_ACUTE)]),
}

PUNCTUATION_MAP = {"-": (-1,)}
for i, c in enumerate('.,;?!:„“”‘’””«»"\'`「」—–|\\()/[]()‹›{}<>'):
    PUNCTUATION_MAP[c] = (1, i)
for i, c in enumerate("@&€£§%‰$"):
    PUNCTUATION_MAP[c] = (2, i)
PUNCTUATION_MAP["_"] = (3, False, False, 1)
PUNCTUATION_MAP["="] = (3, False, False, 2)
PUNCTUATION_MAP["^"] = (3, False, False, 2)
PUNCTUATION_MAP["+"] = (3, False, True, 2)
PUNCTUATION_MAP["×"] = (3, False, True, 2)
PUNCTUATION_MAP["*"] = (3, False, True, 3)
PUNCTUATION_MAP["#"] = (3, False, True, 4)
PUNCTUATION_MAP["~"] = (3, True, False, 1)
PUNCTUATION_MAP["≈"] = (3, True, False, 2)

def matches_initial(title: str, letter: str) -> bool:
    """Checks whether the name of the program starts with the given letter (including the resolution Ch, Č, Š, Ž, Ø...)."""
    clean = (title or "").lstrip("„“\"'«»([ ")
    if not clean:
        return False
    low = clean.lower()
    target = letter.lower()

    if target == "0-9":
        return clean[0].isdigit()

    if target == "ch":
        return low.startswith("ch")
    if target == "c" and low.startswith("ch"):
        return False

    if target in ("č", "š", "ž", "ř", "ď", "ť", "ň", "ľ"):
        return low.startswith(target)

    if target in ("c", "s", "z", "r", "d", "t", "n", "l"):
        if low[0] in ("č", "š", "ž", "ř", "ď", "ť", "ň", "ľ"):
            return False
        base_first = unicodedata.normalize("NFKD", low[0])[0]
        return base_first == target

    base_first = unicodedata.normalize("NFKD", low[0])[0]
    return base_first == target
