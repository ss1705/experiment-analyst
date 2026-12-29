"""Guardrail G4: model-written text in a report may use only numbers that code wrote.

Checks that each number appears in the facts, not that it is used for the right thing.
"""
import re

# A date is one value. Otherwise: an optional sign (not the dash in "5-7"), digits, and "%".
NUMBER = re.compile(r"(\d{4}-\d{2}-\d{2})|((?<!\d)[-+−])?(\d{1,3}(?:,\d{3})+(?!\d)|\d+)"
                    r"((?:\.\d+)?(?:e[-+]?\d+)?)(\s?(?:%|per\s?cent\b))?", re.IGNORECASE)
CITATION = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
# Quantities written as words. "one" and "two" are left out: they mostly refer to things ("the two
# groups"), so a wrong one written as a word passes. Ordinals are not quantities.
WORDS = re.compile(
    r"\b(zero|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|"
    r"eighty|ninety|hundreds?|thousands?|millions?|billions?|dozens?|twice|thrice|"
    r"doubl(?:e[ds]?|ing)|tripl(?:e[ds]?|ing)|half|halv(?:e[ds]?|ing)|quarters?)\b", re.IGNORECASE)


def _citations(text: str) -> set[str]:
    return {n.strip() for group in CITATION.findall(text) for n in group.split(",")}


def _numbers(text: str) -> list[tuple[str, str, str]]:
    """(sign, value, as written) for every number outside citation brackets."""
    found = []
    for match in NUMBER.finditer(CITATION.sub(" ", text)):
        day, sign, whole, rest, percent = match.groups()
        value = day or whole.replace(",", "") + rest + ("%" if percent else "")
        found.append(("-" if sign in ("-", "−") else sign or "", value, match.group().strip()))
    return found


def check(text: str, facts: str) -> tuple[int, list[str]]:
    """(how many numbers, number words and citations were checked, those not in the facts)."""
    signs: dict[str, set[str]] = {}
    for sign, value, _ in _numbers(facts):
        signs.setdefault(value, set()).add("-" if sign == "-" else "+")
    numbers, missing = _numbers(text), []
    for sign, value, written in numbers:
        known = signs.get(value, set())
        # Without a sign a number may refer to either; a written sign must agree.
        if not known or (sign and ("-" if sign == "-" else "+") not in known):
            missing.append(written)
    words = [w.lower() for w in WORDS.findall(text)]
    have = {w.lower() for w in WORDS.findall(facts)}
    missing += [w for w in words if w not in have]
    cited = _citations(text)
    missing += [f"[{n}]" for n in sorted(cited - _citations(facts))]
    return len(numbers) + len(words) + len(cited), missing
