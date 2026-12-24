"""Splits a document into sentences and keeps the exact text between them, so an export can rebuild it."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from typing import NamedTuple

MAX_SEGMENT = 2000
# The full abbreviations are English. A single letter is an initial in any language.
ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "prof", "st", "no", "e.g", "i.e", "etc", "vs", "inc", "ltd", "fig", "approx"}
LONGEST_ABBREVIATION = 8
# A sentence ends at a space before something that is not in lower case. Chinese and Japanese have no space there.
BOUNDARY = re.compile(
    r"""(?<=[.!?؟।])["'”’»)]*(\s+)(?=["'“‘„«(¿¡]{0,3}([^\W_]))|(?<=[。！？])[」』”’）"']*(\s*)(?=[^\s。！？」』”’）"'])"""
)
SPACE = re.compile(r"\s+")


class Piece(NamedTuple):
    before: str  # white space before the sentence
    text: str


def split(document: str) -> tuple[list[Piece], str]:
    """The sentences, and the white space after the last one."""
    pieces: list[Piece] = []
    pending = ""
    for before, line in _lines(document):
        pending += before
        for space, sentence in _sentences(line):
            pieces += _short(Piece(pending + space, sentence))
            pending = ""
    return pieces, pending


def join(pieces: Sequence[Piece], tail: str) -> str:
    return "".join(p.before + p.text for p in pieces) + tail


def _lines(document: str) -> Iterator[tuple[str, str]]:
    """Each line without the space around it, after the space before it. The end of the text comes last."""
    start, before = 0, ""
    for space in SPACE.finditer(document):
        if "\n" not in space[0] and space.start() > 0 and space.end() < len(document):
            continue
        if space.start() > start:
            yield before, document[start : space.start()]
            before = ""
        before += space[0]
        start = space.end()
    if start < len(document):
        yield before, document[start:]
    else:
        yield before, ""


def _sentences(line: str) -> Iterator[tuple[str, str]]:
    start, space = 0, ""
    for match in BOUNDARY.finditer(line):
        gap = 1 if match[2] else 3
        end = match.start(gap)
        if match[2] and (
            match[2].islower() or _is_abbreviation(line[max(start, end - LONGEST_ABBREVIATION) : end])
        ):
            continue
        yield space, line[start:end]
        space, start = match[gap], match.end(gap)
    if start < len(line):
        yield space, line[start:]


def _is_abbreviation(end: str) -> bool:
    word = re.search(r"(?:^|(?<=[^\w.]))([\w.]+)\.$", end)
    return word is not None and (word[1].lower() in ABBREVIATIONS or (len(word[1]) == 1 and word[1].isalpha()))


def _short(piece: Piece) -> Iterator[Piece]:
    """Cuts text that has no sentence ends, so that it stays possible to edit and compare."""
    before, text = piece
    while len(text) > MAX_SEGMENT:
        cut = max(text.rfind(" ", 1, MAX_SEGMENT), text.rfind("\t", 1, MAX_SEGMENT))
        head = text[:cut].rstrip() if cut > 0 else text[:MAX_SEGMENT]
        yield Piece(before, head)
        rest = text[len(head) :]
        text = rest.lstrip()
        before = rest[: len(rest) - len(text)]
    yield Piece(before, text)
