"""The AI drafts the segments that are still empty, a few per job. Drafts that break a rule are not stored."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from foundation.application.ports import LanguageModel
from foundation.domain.errors import LimitReached, Unavailable
from products.glossary_translation_studio.domain.drafting import (
    BATCH,
    BATCH_CHARACTERS,
    INSTRUCTIONS,
    Checked,
    Drafts,
    build_prompt,
    verify,
)
from products.glossary_translation_studio.domain.projects import Document, Origin, Segment, Task, suggested

from .documents import current_document, find_matches, start_task
from .ports import StudioUnits
from .storage import need_project

PRODUCT = "glossary-translation-studio"
DRAFT_JOB = "translation_studio.draft"
SIMILAR_FROM, SIMILAR = 50, 3
SHOWN = 500


class Drafting:
    def __init__(self, units: StudioUnits, model: LanguageModel):
        self._units, self._model = units, model

    async def start(self, org_id: UUID, document_id: UUID, limit: int, actor: str) -> Document:
        payload = {"left": limit, "actor": actor}
        return await start_task(self._units, org_id, document_id, Task.DRAFT, DRAFT_JOB, payload)

    async def draft(self, org_id: UUID, document_id: UUID, run: int, after: int, left: int, actor: str) -> None:
        async with self._units(org_id) as unit:
            document = await current_document(unit.store, document_id, run, after)
            if document is None:
                return
            waiting = _batch(await unit.store.waiting_segments(document_id, after, min(BATCH, left)))
            if not waiting:
                await unit.store.finish_task(document_id, run)
                return
            project = await need_project(unit.store, document.project_id)
            terms, plan = await unit.store.terms(project.id), await unit.store.plan()
        matches = await find_matches(self._units, org_id, project.id, waiting, SIMILAR_FROM, SIMILAR)
        sources = {s.position: s.source for s in waiting}
        similar = {position: [(m.source, m.target) for m in found] for position, found in matches.items()}
        try:
            drafts = await self._model.structured(
                org_id=org_id, plan=plan, product=PRODUCT, system=INSTRUCTIONS, schema=Drafts,
                prompt=build_prompt(sources, similar, terms, project.source_lang, project.target_lang),
            )
        except (LimitReached, Unavailable) as e:
            async with self._units(org_id) as unit:
                await unit.store.finish_task(document_id, run, e.message)
            return
        checked = verify(drafts, sources, terms, project.target_lang)
        await self._save(org_id, document, waiting, checked, left - len(waiting), actor)

    async def _save(
        self, org_id: UUID, document: Document, segments: list[Segment], checked: list[Checked], left: int, actor: str
    ) -> None:
        good = {c.position: c.target for c in checked if not c.problems}
        rejected: list[dict[str, Any]] = [
            {"position": c.position, "target": c.target, "reasons": c.problems} for c in checked if c.problems
        ]
        before, end = document.task_result, segments[-1].position
        async with self._units(org_id) as unit:
            run, after = document.task_run, document.task_after
            if await current_document(unit.store, document.id, run, after, lock=True) is None:
                return
            drafted = 0
            for segment in segments:
                if target := good.get(segment.position):
                    change = suggested(segment, target, Origin.AI, None, actor)
                    drafted += await unit.store.change(segment, segment.version, change, actor)
            result = {
                "drafted": before.get("drafted", 0) + drafted,
                "rejected": [*before.get("rejected", []), *rejected][:SHOWN],
            }
            await unit.store.advance_task(document.id, end, result)
            if left > 0:
                payload = {"document_id": str(document.id), "run": run, "after": end, "left": left, "actor": actor}
                await unit.jobs.add(DRAFT_JOB, payload, org_id)
            else:
                await unit.store.finish_task(document.id, run)


def _batch(segments: list[Segment]) -> list[Segment]:
    size = 0
    for i, segment in enumerate(segments):
        size += len(segment.source)
        if i and size > BATCH_CHARACTERS:
            return segments[:i]
    return segments
