"""Documents: adding them, filling them from the memory, and putting the translation back together."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, NotFound
from products.glossary_translation_studio.domain.matching import MAX_TOKENS, FuzzyIndex, Scored, tokenize
from products.glossary_translation_studio.domain.projects import (
    MAX_SEGMENTS,
    Document,
    Origin,
    Segment,
    Status,
    Task,
    Work,
    suggested,
)
from products.glossary_translation_studio.domain.segmenter import Piece, join, split

from .memory import TextMatch, text_match
from .ports import StudioStore, StudioUnits
from .storage import check_room, need_document, need_project

FILL_JOB = "translation_studio.fill"
FILL_AT_ONCE = 100


@dataclass(frozen=True)
class Export:
    name: str
    text: str
    not_approved: Sequence[int]


async def find_matches(
    units: StudioUnits, org_id: UUID, project_id: UUID, segments: Sequence[Segment], minimum: int, limit: int
) -> dict[int, list[TextMatch]]:
    """The best entries of the memory for each segment, by position."""
    async with units(org_id) as unit:
        exact = await unit.store.exact(project_id, {s.source for s in segments})
        entries = await unit.store.tokens(project_id, 1, MAX_TOKENS)

    def compare() -> dict[int, list[Scored[UUID]]]:
        index = FuzzyIndex(entries)
        return {s.position: index.best(tokenize(s.source), minimum, limit, exact.get(s.source)) for s in segments}

    found = await asyncio.to_thread(compare)
    async with units(org_id) as unit:
        pairs = await unit.store.pairs({key for best in found.values() for key, _ in best})
    return {
        s.position: [text_match(s.source, key, score, *pairs[key]) for key, score in found[s.position] if key in pairs]
        for s in segments
    }


async def start_task(
    units: StudioUnits, org_id: UUID, document_id: UUID, task: Task, job: str, payload: dict[str, Any]
) -> Document:
    async with units(org_id) as unit:
        await need_document(unit.store, document_id)
        run = await unit.store.start_task(document_id, task)
        if run is None:
            raise Conflict("This document is being worked on. Wait until that is done.")
        await unit.jobs.add(job, payload | {"document_id": str(document_id), "run": run, "after": 0}, org_id)
        return await need_document(unit.store, document_id)


async def current_document(
    store: StudioStore, document_id: UUID, run: int, after: int, *, lock: bool = False
) -> Document | None:
    """The document, if this part of this run is still to be done."""
    document = await store.document(document_id, lock=lock)
    if document is None or document.task_status is not Work.WORKING:
        return None
    return document if (document.task_run, document.task_after) == (run, after) else None


class Documents:
    def __init__(self, units: StudioUnits):
        self._units = units

    async def add(self, org_id: UUID, project_id: UUID, name: str, text: str, actor: str) -> Document:
        pieces, tail = await asyncio.to_thread(split, text)
        if not pieces:
            raise InvalidInput("The document has no text.")
        if len(pieces) > MAX_SEGMENTS:
            raise InvalidInput(f"The document has {len(pieces):,} segments. The limit is {MAX_SEGMENTS:,}. Split it.")
        async with self._units(org_id) as unit:
            await need_project(unit.store, project_id)
            await unit.store.lock_storage()
            document_id = await unit.store.add_document(project_id, name, pieces, tail, actor)
            await check_room(unit.store)
            return await need_document(unit.store, document_id)

    async def get(self, org_id: UUID, document_id: UUID) -> Document:
        async with self._units(org_id) as unit:
            return await need_document(unit.store, document_id)

    async def page(self, org_id: UUID, project_id: UUID, before: UUID | None, limit: int) -> list[Document]:
        async with self._units(org_id) as unit:
            await need_project(unit.store, project_id)
            return await unit.store.documents(project_id, before, limit)

    async def delete(self, org_id: UUID, document_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete_document(document_id):
                raise NotFound("There is no such document.")

    async def export(self, org_id: UUID, document_id: UUID, allow_incomplete: bool) -> Export:
        """Segments without a translation keep the source text."""
        async with self._units(org_id) as unit:
            document = await need_document(unit.store, document_id)
            segments, tail = await unit.store.layout(document_id)
        missing = [i for i, (_, _, status) in enumerate(segments, 1) if status is not Status.APPROVED]
        if missing and not allow_incomplete:
            raise Conflict(f"{len(missing):,} of {len(segments):,} segments are not approved.")
        pieces = [Piece(p.before, target if target.strip() else p.text) for p, target, _ in segments]
        return Export(document.name, join(pieces, tail), missing)

    async def start_fill(self, org_id: UUID, document_id: UUID, minimum: int, actor: str) -> Document:
        payload = {"minimum": minimum, "actor": actor}
        return await start_task(self._units, org_id, document_id, Task.FILL, FILL_JOB, payload)

    async def fill(self, org_id: UUID, document_id: UUID, run: int, after: int, minimum: int, actor: str) -> None:
        """Puts the best match into each empty segment, a part of the document per job."""
        async with self._units(org_id) as unit:
            document = await current_document(unit.store, document_id, run, after)
            segments = await unit.store.waiting_segments(document_id, after, FILL_AT_ONCE)
        if document is None:
            return
        matches = await find_matches(self._units, org_id, document.project_id, segments, minimum, 1)
        async with self._units(org_id) as unit:
            if await current_document(unit.store, document_id, run, after, lock=True) is None:
                return
            end = segments[-1].position if segments else after
            changed = 0
            for segment in segments:
                if best := matches[segment.position]:
                    change = suggested(segment, best[0].target, _origin(best[0]), best[0].score, actor)
                    changed += await unit.store.change(segment, segment.version, change, actor)
            filled = document.task_result.get("filled", 0) + changed
            await unit.store.advance_task(document_id, end, {"filled": filled})
            if len(segments) < FILL_AT_ONCE:
                await unit.store.finish_task(document_id, run)
            else:
                payload = {"document_id": str(document_id), "run": run, "after": end}
                await unit.jobs.add(FILL_JOB, payload | {"minimum": minimum, "actor": actor}, org_id)

    async def give_up(self, org_id: UUID, document_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            await unit.store.finish_task(document_id, run, "The app failed while working on this document.")


def _origin(match: TextMatch) -> Origin:
    if match.score == 100:
        return Origin.MEMORY_EXACT
    return Origin.MEMORY_ADAPTED if match.adapted else Origin.MEMORY_FUZZY
