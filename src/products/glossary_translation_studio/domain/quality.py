"""Glossary rules and technical checks for one source and its translation."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from foundation.domain.errors import InvalidInput
from foundation.domain.files import read_table

MAX_TERMS, MAX_TERM, MAX_FORBIDDEN, MAX_NOTE = 1000, 200, 20, 500
COMPOUND_LANGUAGES = {"de", "nl", "sv", "da", "nb", "no"}
SPACED_SCRIPTS = re.compile(r"[A-Za-zÀ-ɏͰ-ӿ]")
PLACEHOLDER = re.compile(
    r"\{\{[^{}]+\}\}|\$\{[^{}]+\}|\{\w*\}|%\(\w+\)[a-zA-Z]|%(?:\d+\$)?[sd@]|</?[A-Za-z][^<>]*>"
)
NUMBER = re.compile(r"\d+(?:[.,\u00a0\u202f\u066b\u066c']\d+)*")
USED = "\x00"  # Stands for a term that was found, so that no other term is found inside it.


@dataclass(frozen=True)
class Term:
    source: str
    target: str
    forbidden: tuple[str, ...] = ()
    note: str = ""

    def __post_init__(self) -> None:
        if not self.source or not self.target:
            raise InvalidInput("A term needs a source and a translation.")
        if max(map(len, (self.source, self.target, *self.forbidden))) > MAX_TERM:
            raise InvalidInput(f"A term can have up to {MAX_TERM} characters: “{self.source[:60]}”.")
        if len(self.forbidden) > MAX_FORBIDDEN or len(self.note) > MAX_NOTE:
            raise InvalidInput(f"The term “{self.source[:60]}” has too many forbidden translations or a long note.")

    @property
    def translated(self) -> bool:
        return self.source != self.target


@dataclass(frozen=True)
class Issue:
    severity: Literal["error", "warning"]  # An error blocks submitting and approving.
    rule: str
    message: str


def split_forbidden(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in text.split(";") if part.strip())


def parse_glossary(text: str) -> list[Term]:
    columns, rows = read_table(text.encode(), "The glossary")
    if not {"source", "target"} <= columns:
        raise InvalidInput("The glossary CSV needs a header row with 'source' and 'target'.")
    terms = []
    for row in rows:
        if row["source"] and row["target"]:
            forbidden = split_forbidden(row.get("forbidden", ""))
            terms.append(Term(row["source"], row["target"], forbidden, row.get("note", "")))
        if len(terms) > MAX_TERMS:
            raise InvalidInput(f"A glossary can have up to {MAX_TERMS:,} terms.")
    if not terms:
        raise InvalidInput("The glossary has no complete rows.")
    return terms


class Text:
    """A text in which many terms are looked up. Most are ruled out without a regular expression."""

    def __init__(self, text: str):
        self.text, self._folded = text, _fold(text)

    def has(self, term: str, inflected: bool, lang: str = "") -> bool:
        start, pattern = _pattern(term, inflected, lang)
        return start in self._folded and pattern.search(self.text) is not None

    def without(self, term: str, inflected: bool, lang: str = "") -> Text:
        start, pattern = _pattern(term, inflected, lang)
        if start not in self._folded:
            return self
        return Text(pattern.sub(lambda m: m["lead"] + USED, self.text))


@lru_cache(maxsize=50_000)
def _pattern(term: str, inflected: bool, lang: str) -> tuple[str, re.Pattern[str]]:
    """The letters that any match contains, and a pattern for whole words. An inflected word may change its
    last two letters and add an ending. In languages with compounds it may also be the end of a longer word."""
    if not SPACED_SCRIPTS.search(term):
        return _fold(term), re.compile("(?P<lead>)" + re.escape(term))  # No spaces between words.
    stems, parts = [], []
    for word in term.split():
        open_end = inflected and len(word) >= 5
        stems.append(word[: max(4, len(word) - 2)] if open_end else word)
        ending = r"\w*+" if open_end else r"\w{0,2}" if inflected else r"(?:s|es)?"
        parts.append(re.escape(stems[-1]) + ending)
    lead = "(?P<lead>)"
    if inflected and len(term) >= 5 and lang.lower()[:2] in COMPOUND_LANGUAGES:
        first = re.escape(stems[0])
        # Atomic if the ending is open: trying later places in the same word could not change the result.
        lead = rf"(?P<lead>(?>\w*?(?={first})))" if parts[0].endswith("+") else r"(?P<lead>\w*?)"
    return _fold(stems[0]), re.compile(r"(?<!\w)" + lead + r"\s+".join(parts) + r"(?!\w)", re.I)


def _fold(text: str) -> str:
    """Lower case in which everything that a pattern without case treats as equal is equal."""
    return text.casefold().replace("ı", "i").replace("\u0307", "")


def terms_in(source: str, terms: Iterable[Term]) -> list[Term]:
    """Glossary terms used in the source. A longer term hides shorter terms inside it."""
    found, text = [], Text(source)
    for term in sorted(terms, key=lambda t: -len(t.source)):
        if text.has(term.source, False):
            found.append(term)
            text = text.without(term.source, False)
    return found


def term_ok(term: Term, target: str, lang: str) -> bool:
    return Text(target).has(term.target, term.translated, lang)


def _difference(a: Counter[str], b: Counter[str]) -> str:
    parts = [f"missing {', '.join(a - b)}"] if a - b else []
    parts += [f"unexpected {', '.join(b - a)}"] if b - a else []
    return "; ".join(parts)


def _numbers(text: str) -> Counter[str]:
    found = NUMBER.findall(PLACEHOLDER.sub(" ", text))
    return Counter("".join(str(int(c)) for c in number if c.isdecimal()) for number in found)


def check(source: str, target: str, terms: Sequence[Term], lang: str) -> list[Issue]:
    if not target.strip():
        return [Issue("error", "empty", "The translation is empty.")]
    issues, used, text = [], terms_in(source, terms), Text(target)
    for term in used:
        # Correct uses go first, so a forbidden word inside the right term is not reported.
        rest = text.without(term.target, term.translated, lang)
        if bad := next((f for f in term.forbidden if rest.has(f, True, lang)), None):
            message = f"Do not translate '{term.source}' as '{bad}'. Use '{term.target}'."
            issues.append(Issue("error", "forbidden-term", message))
        elif not text.has(term.target, term.translated, lang):
            message = f"'{term.source}' must be translated as '{term.target}'."
            issues.append(Issue("error", "missing-term", message))
    before, after = Counter(PLACEHOLDER.findall(source)), Counter(PLACEHOLDER.findall(target))
    if before != after:
        message = f"Placeholders or tags differ: {_difference(before, after)}."
        issues.append(Issue("error", "placeholder", message))
    wanted, got = _numbers(source), _numbers(target)
    if wanted != got:
        message = f"Numbers differ: {', '.join(wanted) or 'none'} in the source, {', '.join(got) or 'none'} here."
        issues.append(Issue("warning", "numbers", message))
    keeps_name = bool(used) and not any(t.translated for t in used)
    if source == target and not keeps_name and re.search(r"[^\W\d_]{4,}", source):
        issues.append(Issue("warning", "untranslated", "The translation is identical to the source."))
    return issues


def errors_in(issues: Iterable[Issue]) -> list[str]:
    return [i.message for i in issues if i.severity == "error"]
