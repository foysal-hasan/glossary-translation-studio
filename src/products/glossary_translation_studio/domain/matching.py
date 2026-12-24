"""Finding similar sentences in the translation memory while a person works.

The score is an edit distance in words. `FuzzyIndex` gives the same scores as comparing every pair, but first
works out the best score that each sentence could reach, and compares only those that can still win.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Hashable, Iterable, Sequence
from difflib import SequenceMatcher
from typing import NamedTuple

import regex

TOKEN = regex.compile(r"\{\{?[^{}]*\}?\}|%\(?\w*\)?[sd]|<[^<>]+>|\d+(?:[.,:]\d+)*|\w+(?:['’-]\w+)*|[^\w\s]")
NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
SAME_WORD = 0.75  # A typo or another ending of the same word.
OTHER_NUMBER = 0.5
MAX_TOKENS = 400  # Longer texts match only if they are identical.
MAX_WORD = 60
MAX_WORK = 3_000_000  # Compared pairs of words in one lookup. Ordinary memories need far fewer.


def tokenize(text: str) -> list[str]:
    return TOKEN.findall(text.casefold().replace("’", "'"))


def _alike(a: str, b: str) -> float | None:
    """The cost of changing one word into another, if it is less than replacing it."""
    if a[0].isalpha() and b[0].isalpha():
        if max(len(a), len(b)) > MAX_WORD:
            return None
        ratio = SequenceMatcher(None, a, b, autojunk=False).ratio()
        return 1 - ratio if ratio >= SAME_WORD else None
    return OTHER_NUMBER if NUMBER.fullmatch(a) and NUMBER.fullmatch(b) else None


def _score(distance: float, longest: int) -> int:
    return min(99, round(100 * (1 - distance / longest)))


def similarity(a: str, b: str) -> int:
    """0 to 100. Only identical text has 100."""
    if a == b:
        return 100
    x, y = tokenize(a), tokenize(b)
    if not x or not y:
        return 0
    known: dict[tuple[str, str], float] = {}
    for left in set(x):
        for right in set(y):
            cost = 0.0 if left == right else _alike(left, right)
            if cost is not None:
                known[left, right] = cost
    return _score(_distance(x, y, known), max(len(x), len(y)))


def _distance(x: Sequence[str], y: Sequence[str], costs: dict[tuple[str, str], float]) -> float:
    previous = [float(j) for j in range(len(y) + 1)]
    for i, left in enumerate(x, 1):
        row = [float(i)]
        for j, right in enumerate(y, 1):
            changed = previous[j - 1] + costs.get((left, right), 1.0)
            row.append(min(previous[j] + 1, row[j - 1] + 1, changed))
        previous = row
    return previous[-1]


def _letters(word: str) -> int:
    """A bit for each letter in the word."""
    bits = 0
    for letter in word:
        bits |= 1 << (ord(letter) & 63)
    return bits


class Scored[K](NamedTuple):
    id: K
    score: int


class FuzzyIndex[K: Hashable]:
    """The memory of one project. `entries` holds ids and tokens, the newest first: newer entries win ties."""

    def __init__(self, entries: Iterable[tuple[K, Sequence[str]]]):
        self._entries = [(key, tokens) for key, tokens in entries if 0 < len(tokens) <= MAX_TOKENS]
        self._numbers: list[str] = []
        self._words: defaultdict[int, list[tuple[str, int]]] = defaultdict(list)  # by length, with their letters
        self._known: set[str] = set()
        for token in {t for _, tokens in self._entries for t in tokens}:
            self._known.add(token)
            if NUMBER.fullmatch(token):
                self._numbers.append(token)
            elif token[0].isalpha():
                self._words[len(token)].append((token, _letters(token)))
        self._order = {key: i for i, (key, _) in enumerate(self._entries)}
        self._near: dict[str, dict[str, float]] = {}

    def _near_to(self, word: str) -> dict[str, float]:
        """Tokens of the memory that cost less than 1 to change into this word."""
        if word not in self._near:
            near = {word: 0.0} if word in self._known else {}
            if NUMBER.fullmatch(word):
                near |= {n: OTHER_NUMBER for n in self._numbers if n != word}
            elif word[0].isalpha():
                letters = _letters(word)
                for length, others in self._words.items():
                    # Two words are alike if they share this many letters. A letter that the other word
                    # does not have cannot be shared.
                    shared = SAME_WORD * (length + len(word)) / 2
                    if min(length, len(word)) < shared:
                        continue
                    for other, theirs in others:
                        if (
                            len(word) - (letters & ~theirs).bit_count() >= shared
                            and length - (theirs & ~letters).bit_count() >= shared
                            and other != word
                            and (cost := _alike(word, other)) is not None
                        ):
                            near[other] = cost
            self._near[word] = near
        return self._near[word]

    def best(self, tokens: Sequence[str], minimum: int, limit: int, exact: K | None = None) -> list[Scored[K]]:
        """`exact` is the entry with the same text, which tokens cannot tell."""
        found = [Scored(exact, 100)] if exact is not None else []
        if not 0 < len(tokens) <= MAX_TOKENS:
            return found
        costs: dict[tuple[str, str], float] = {}
        cheapest: dict[str, float] = {}
        for word in set(tokens):
            for other, cost in self._near_to(word).items():
                costs[word, other] = cost
                cheapest[other] = min(cost, cheapest.get(other, 1.0))
        work = 0
        for highest, _, key, others in self._candidates(tokens, cheapest, minimum):
            enough = len(found) >= limit and highest < sorted((f.score for f in found), reverse=True)[limit - 1]
            work += len(tokens) * len(others)
            if enough or work > MAX_WORK:
                break
            score = _score(_distance(tokens, others, costs), max(len(tokens), len(others)))
            if score >= minimum and key != exact:
                found.append(Scored(key, score))
        return sorted(found, key=lambda f: (-f.score, self._order.get(f.id, 0)))[:limit]

    def _candidates(
        self, tokens: Sequence[str], cheapest: dict[str, float], minimum: int
    ) -> list[tuple[int, int, K, Sequence[str]]]:
        """Entries that could reach the minimum, with their highest possible score, best first."""
        size, candidates = len(tokens), []
        for i, (key, others) in enumerate(self._entries):
            longest = max(size, len(others))
            if 100 * min(size, len(others)) < minimum * longest:
                continue
            # Each token of the entry is removed at a cost of 1, or changed at the lowest known cost or more.
            least = max(sum([cheapest.get(t, 1.0) for t in others]), abs(size - len(others)))
            highest = _score(least, longest)
            if highest >= minimum:
                candidates.append((highest, i, key, others))
        candidates.sort(key=lambda c: (-c[0], c[1]))
        return candidates


def adapt_numbers(new_source: str, old_source: str, old_target: str) -> str | None:
    """If two sources differ only in numbers, the old translation with the new numbers. None if that is unsafe."""
    if NUMBER.sub("#", new_source) != NUMBER.sub("#", old_source):
        return None
    before = NUMBER.findall(old_source)
    pairs = set(zip(before, NUMBER.findall(new_source), strict=True))
    changes = {old: new for old, new in pairs if old != new}
    if not changes or len({old for old, _ in pairs}) != len(pairs):
        return None  # Nothing to change, or one old number would need two new values.
    if any(re.search(r"[.,:]", old + new) for old, new in changes.items()):
        return None  # Separators differ between languages, so a person must decide.
    in_target = NUMBER.findall(old_target)
    if any(in_target.count(old) != before.count(old) for old in changes):
        return None
    return NUMBER.sub(lambda m: changes.get(m[0], m[0]), old_target)
