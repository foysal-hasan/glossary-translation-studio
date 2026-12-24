"""The translation memory: searching it while a person works, and importing and exporting it."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound
from products.glossary_translation_studio.domain.matching import FuzzyIndex, adapt_numbers, tokenize
from products.glossary_translation_studio.domain.projects import Project
from products.glossary_translation_studio.domain.tmx import write_tmx

from .meaning import Meaning, prepare_meaning, text_vector
from .ports import Entry, Isolated, StudioUnits
from .storage import check_room, need_project, need_segment

IMPORT_JOB = "translation_studio.import"
SHOWN = 5
SUGGESTED_FROM = 60
MIN_COSINE = 0.72


@dataclass(frozen=True)
class TextMatch:
    id: UUID
    score: int
    source: str
    target: str
    adapted: bool  # The numbers in the target were changed to those of the new source.


@dataclass(frozen=True)
class MeaningMatch:
    id: UUID
    source: str
    target: str
    similarity: float


@dataclass(frozen=True)
class Matches:
    matches: Sequence[TextMatch]
    similar: Sequence[MeaningMatch]
    meaning: Meaning


class Memory:
    def __init__(self, units: StudioUnits, isolated: Isolated):
        self._units, self._isolated = units, isolated

    async def suggest(self, org_id: UUID, segment_id: UUID) -> Matches:
        async with self._units(org_id) as unit:
            segment = await need_segment(unit.store, segment_id)
        return await self.search(org_id, segment.project_id, segment.source, SUGGESTED_FROM, True)

    async def search(self, org_id: UUID, project_id: UUID, text: str, minimum: int, by_meaning: bool) -> Matches:
        """Similar text is found in this request. Similar meaning is added if its embedding is ready."""
        tokens = tokenize(text)
        size = len(tokens)
        async with self._units(org_id) as unit:
            store = unit.store
            project = await need_project(store, project_id)
            exact = (await store.exact(project_id, [text])).get(text)
            near_size = await store.tokens(project_id, -(-size * minimum // 100), size * 100 // minimum)
            vector, meaning = None, Meaning.NOT_WANTED
            if by_meaning:
                vector, meaning = await text_vector(unit, org_id, project, text)
            near = {} if vector is None else await store.nearest(project_id, vector, SHOWN)
        found = await asyncio.to_thread(lambda: FuzzyIndex(near_size).best(tokens, minimum, SHOWN, exact))
        scores = {key: score for key, score in found}
        similar = {k: s for k, s in near.items() if s >= MIN_COSINE and k not in scores}
        async with self._units(org_id) as unit:
            pairs = await unit.store.pairs([*scores, *similar])
        return Matches(
            [text_match(text, key, score, *pairs[key]) for key, score in scores.items() if key in pairs],
            [MeaningMatch(k, *pairs[k], round(s, 3)) for k, s in similar.items() if k in pairs],
            meaning,
        )

    async def page(self, org_id: UUID, project_id: UUID, before: UUID | None, limit: int) -> list[Entry]:
        async with self._units(org_id) as unit:
            await need_project(unit.store, project_id)
            return await unit.store.entries(project_id, before, limit)

    async def delete(self, org_id: UUID, project_id: UUID, entry_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete_entry(project_id, entry_id):
                raise NotFound("There is no such memory entry.")

    async def export(self, org_id: UUID, project_id: UUID) -> str:
        async with self._units(org_id) as unit:
            project = await need_project(unit.store, project_id)
            pairs = await unit.store.all_pairs(project_id)
        return await asyncio.to_thread(write_tmx, pairs, project.source_lang, project.target_lang)

    async def start_import(self, org_id: UUID, project_id: UUID, text: str, actor: str) -> Project:
        async with self._units(org_id) as unit:
            await need_project(unit.store, project_id)
            run = await unit.store.start_import(project_id, text)
            if run is None:
                raise Conflict("Another file is being imported. Wait until it is done.")
            await unit.jobs.add(IMPORT_JOB, {"project_id": str(project_id), "run": run, "actor": actor}, org_id)
            return await need_project(unit.store, project_id)

    async def run_import(self, org_id: UUID, project_id: UUID, run: int, actor: str) -> None:
        async with self._units(org_id) as unit:
            project = await unit.store.project(project_id)
            text = await unit.store.pending_import(project_id, run)
        if project is None or text is None:
            return
        try:
            pairs, skipped = await self._isolated.read_tmx(text, project.source_lang, project.target_lang)
            async with self._units(org_id) as unit:
                await unit.store.lock_storage()
                if not await unit.store.finish_import(
                    project_id, run, {"imported": len(dict(pairs)), "skipped": skipped}, None
                ):
                    return
                await unit.store.remember(project_id, list(dict(pairs).items()), "tmx", actor)
                await check_room(unit.store)
                await prepare_meaning(unit, org_id, project)
        except (InvalidInput, LimitReached) as e:
            await self.fail_import(org_id, project_id, run, e.message)

    async def fail_import(
        self, org_id: UUID, project_id: UUID, run: int, error: str = "The app failed while importing this file."
    ) -> None:
        async with self._units(org_id) as unit:
            await unit.store.finish_import(project_id, run, {}, error)


def text_match(text: str, key: UUID, score: int, source: str, target: str) -> TextMatch:
    adapted = adapt_numbers(text, source, target)
    return TextMatch(key, score, source, adapted or target, adapted is not None)


