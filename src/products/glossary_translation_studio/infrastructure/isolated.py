"""Reads TMX files and measures projects in a child process, because hostile text can take very long."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from foundation.infrastructure.limited import LimitedProcess
from products.glossary_translation_studio.application.ports import Pair
from products.glossary_translation_studio.domain.quality import Term

DOMAIN = "products.glossary_translation_studio.domain"


class ChildProcess:
    def __init__(self) -> None:
        self._process = LimitedProcess(seconds=60)

    async def read_tmx(self, text: str, source_lang: str, target_lang: str) -> tuple[list[Pair], int]:
        request = {"text": text, "source_lang": source_lang, "target_lang": target_lang}
        found = await self._process.run(f"{DOMAIN}.tmx:read_tmx", request)
        return [(source, target) for source, target in found["pairs"]], found["skipped"]

    async def measure(self, segments: Sequence[dict[str, str]], terms: Sequence[Term], lang: str) -> dict[str, Any]:
        request = {"segments": list(segments), "terms": [asdict(t) for t in terms], "lang": lang}
        return await self._process.run(f"{DOMAIN}.metrics:measure", request)
