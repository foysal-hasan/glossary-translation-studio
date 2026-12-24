"""TMX 1.4 import and export, the exchange format of translation tools.

The parser refuses every entity declaration, so a small file cannot expand into gigabytes, and it never loads
another file. It reads one event at a time and keeps only the texts it needs."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, NoReturn
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

from foundation.domain.errors import InvalidInput

from .projects import MAX_TARGET, base_language
from .segmenter import MAX_SEGMENT

MAX_PAIRS, MAX_DEPTH = 50_000, 50
NOT_XML = re.compile(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


class _Reader:
    def __init__(self, source_lang: str, target_lang: str):
        self._wanted = (_code(source_lang), _code(target_lang))
        self._found: dict[str, str] = {}
        self._lang = ""
        self._text: list[str] | None = None
        self._depth = 0
        self.pairs: list[tuple[str, str]] = []
        self.skipped = 0

    def parse(self, text: str) -> None:
        parser = expat.ParserCreate(encoding="utf-8")
        parser.buffer_text = True
        parser.StartElementHandler = self._start
        parser.EndElementHandler = self._end
        parser.CharacterDataHandler = self._characters
        parser.EntityDeclHandler = _refuse_entities
        parser.SkippedEntityHandler = _refuse_entities
        try:
            parser.Parse(text.lstrip("\ufeff").encode(), True)
        except expat.ExpatError as e:
            raise InvalidInput(f"The TMX file is not valid XML: {e}.") from e

    def _start(self, name: str, attributes: Mapping[str, str]) -> None:
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise InvalidInput("The TMX file is nested too deeply.")
        if name == "tu":
            self._found = {}
        elif name == "tuv":
            self._lang = _code(attributes.get("xml:lang") or attributes.get("lang") or "")
        elif name == "seg":
            self._text = []

    def _characters(self, text: str) -> None:
        if self._text is not None:
            self._text.append(text)

    def _end(self, name: str) -> None:
        self._depth -= 1
        if name == "seg" and self._text is not None:
            self._found.setdefault(self._lang, "".join(self._text).strip())
            self._text = None
        elif name == "tu":
            self._add_pair()

    def _add_pair(self) -> None:
        source, target = (self._text_in(lang) for lang in self._wanted)
        if not source or not target:
            return
        if len(source) > MAX_SEGMENT or len(target) > MAX_TARGET:
            self.skipped += 1
            return
        self.pairs.append((source, target))
        if len(self.pairs) > MAX_PAIRS:
            raise InvalidInput(f"A TMX file can have up to {MAX_PAIRS:,} entries. Split it.")

    def _text_in(self, lang: str) -> str | None:
        """The exact variant, such as zh-TW, or else the first one of the same language."""
        if lang in self._found:
            return self._found[lang]
        base = base_language(lang)
        return next((text for code, text in self._found.items() if base_language(code) == base), None)


def _code(lang: str) -> str:
    return lang.replace("_", "-").lower()


def _refuse_entities(*_: Any) -> NoReturn:
    raise InvalidInput("TMX files that declare or need their own entities are not accepted.")


def read_tmx(request: Mapping[str, str]) -> dict[str, Any]:
    """Runs in a child process. Returns the pairs and how many were too long to keep."""
    reader = _Reader(request["source_lang"], request["target_lang"])
    reader.parse(request["text"])
    if not reader.pairs:
        raise InvalidInput(
            f"The TMX file has no {request['source_lang']} to {request['target_lang']} entries that can be used."
        )
    return {"pairs": reader.pairs, "skipped": reader.skipped}


def write_tmx(pairs: Iterable[tuple[str, str]], source_lang: str, target_lang: str) -> str:
    languages = [quoteattr(lang) for lang in (source_lang, target_lang)]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<tmx version="1.4">',
        '  <header creationtool="glossary-translation-studio" creationtoolversion="1" segtype="sentence" '
        f'o-tmf="none" adminlang="en" srclang={languages[0]} datatype="plaintext"/>',
        "  <body>",
    ]
    for pair in pairs:
        variants = (
            f"<tuv xml:lang={lang}><seg>{escape(NOT_XML.sub('', text))}</seg></tuv>"
            for lang, text in zip(languages, pair, strict=True)
        )
        lines.append(f"    <tu>{''.join(variants)}</tu>")
    return "\n".join([*lines, "  </body>", "</tmx>", ""])
