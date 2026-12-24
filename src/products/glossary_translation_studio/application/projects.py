"""Projects, their glossaries and their quality figures."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound
from products.glossary_translation_studio.domain.projects import Project
from products.glossary_translation_studio.domain.quality import MAX_TERMS, Term, parse_glossary
from products.glossary_translation_studio.domain.segmenter import split

from .meaning import prepare_meaning
from .ports import Figures, Isolated, SavedTerm, StudioStore, StudioUnits
from .storage import check_room, need_project

FIGURES_JOB = "translation_studio.figures"
MAX_PROJECTS = 200
MAX_MEASURED = 30_000_000  # characters


class Projects:
    def __init__(self, units: StudioUnits, isolated: Isolated, sample: Mapping[str, Any]):
        self._units, self._isolated, self._sample = units, isolated, sample

    async def add(self, org_id: UUID, name: str, source_lang: str, target_lang: str, actor: str) -> Project:
        if source_lang.lower() == target_lang.lower():
            raise InvalidInput("Choose two different languages.")
        async with self._units(org_id) as unit:
            return await _add_project(unit.store, name, source_lang, target_lang, actor)

    async def add_sample(self, org_id: UUID, actor: str) -> Project:
        pieces, tail = split(self._sample["document"]["text"])
        async with self._units(org_id) as unit:
            project = await _add_project(unit.store, **self._sample["project"], actor=actor)
            await unit.store.save_terms(project.id, parse_glossary(self._sample["glossary"]), actor)
            await unit.store.remember(project.id, [(s, t) for s, t in self._sample["memory"]], "sample", actor)
            await unit.store.add_document(project.id, self._sample["document"]["name"], pieces, tail, actor)
            await check_room(unit.store)
            await prepare_meaning(unit, org_id, project)
        return project

    async def get(self, org_id: UUID, project_id: UUID) -> Project:
        async with self._units(org_id) as unit:
            return await need_project(unit.store, project_id)

    async def page(self, org_id: UUID, before: UUID | None, limit: int) -> list[Project]:
        async with self._units(org_id) as unit:
            return await unit.store.projects(before, limit)

    async def delete(self, org_id: UUID, project_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete_project(project_id):
                raise NotFound("There is no such project.")

    async def terms(self, org_id: UUID, project_id: UUID, before: UUID | None, limit: int) -> list[SavedTerm]:
        async with self._units(org_id) as unit:
            await need_project(unit.store, project_id)
            return await unit.store.term_page(project_id, before, limit)

    async def save_terms(self, org_id: UUID, project_id: UUID, terms: list[Term], actor: str) -> int:
        async with self._units(org_id) as unit:
            await need_project(unit.store, project_id, lock=True)
            await unit.store.save_terms(project_id, terms, actor)
            if await unit.store.term_count(project_id) > MAX_TERMS:
                raise LimitReached(f"A glossary can have up to {MAX_TERMS:,} terms.")
        return len(terms)

    async def import_glossary(self, org_id: UUID, project_id: UUID, text: str, actor: str) -> int:
        return await self.save_terms(org_id, project_id, parse_glossary(text), actor)

    async def delete_term(self, org_id: UUID, project_id: UUID, term_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete_term(project_id, term_id):
                raise NotFound("There is no such term.")

    async def figures(self, org_id: UUID, project_id: UUID) -> Figures:
        async with self._units(org_id) as unit:
            figures = await unit.store.figures(project_id)
        if figures is None:
            raise NotFound("There is no such project.")
        return figures

    async def start_figures(self, org_id: UUID, project_id: UUID) -> Figures:
        async with self._units(org_id) as unit:
            await need_project(unit.store, project_id)
            run = await unit.store.start_figures(project_id)
            if run is None:
                raise Conflict("The figures are being worked out already.")
            await unit.jobs.add(FIGURES_JOB, {"project_id": str(project_id), "run": run}, org_id)
        return await self.figures(org_id, project_id)

    async def work_out_figures(self, org_id: UUID, project_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            project, figures = await unit.store.project(project_id), await unit.store.figures(project_id)
            if project is None or figures is None or figures.run != run:
                return
            small = await unit.store.segment_characters(project_id) <= MAX_MEASURED
            segments = await unit.store.measured_segments(project_id) if small else []
            terms = await unit.store.terms(project_id)
        result, error = None, None
        try:
            if not small:
                raise InvalidInput("This project has too much text to work out its figures.")
            result = await self._isolated.measure(segments, terms, project.target_lang)
        except InvalidInput as e:
            error = e.message
        async with self._units(org_id) as unit:
            await unit.store.finish_figures(project_id, run, result, error)

    async def give_up_figures(self, org_id: UUID, project_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            await unit.store.finish_figures(project_id, run, None, "The app failed while working out the figures.")


async def _add_project(store: StudioStore, name: str, source_lang: str, target_lang: str, actor: str) -> Project:
    await store.lock_storage()
    if await store.project_count() >= MAX_PROJECTS:
        raise LimitReached(f"You can have up to {MAX_PROJECTS} projects. Delete one first.")
    return await need_project(store, await store.add_project(name, source_lang, target_lang, actor))
