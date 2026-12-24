"""Embeddings for the search by meaning. They are made only in jobs, because API processes never load the model."""

from __future__ import annotations

from enum import StrEnum
from typing import Any
from uuid import UUID

from foundation.application.ports import Embedder
from products.glossary_translation_studio.domain.projects import Project

from .ports import StudioUnit, StudioUnits

EMBED_JOB = "translation_studio.embed"
TEXT_JOB = "translation_studio.embed_text"
EMBED_AT_ONCE = 64  # The model serves one call at a time, so other work waits for at most one batch.
BATCHES_PER_JOB = 8


class Meaning(StrEnum):
    USED = "used"
    PENDING = "pending"  # a job is embedding this text; ask again in a moment
    NOT_ENGLISH = "not_english"  # the embedding model knows English only
    NOT_WANTED = "not_wanted"


async def prepare_meaning(unit: StudioUnit, org_id: UUID, project: Project) -> None:
    """Call it after every change of the memory, in the same transaction."""
    if project.has_meaning_search and await unit.store.start_embedding(project.id):
        await unit.jobs.add(EMBED_JOB, {"project_id": str(project.id)}, org_id)


async def text_vector(unit: StudioUnit, org_id: UUID, project: Project, text: str) -> tuple[Any | None, Meaning]:
    """The embedding of a text if there is one. If not, a job makes it."""
    if not project.has_meaning_search:
        return None, Meaning.NOT_ENGLISH
    vector = await unit.store.text_vector(text)
    if vector is not None:
        return vector, Meaning.USED
    if await unit.store.want_text_vector(text):
        await unit.jobs.add(TEXT_JOB, {"text": text}, org_id)
    return None, Meaning.PENDING


class Embedding:
    def __init__(self, units: StudioUnits, embedder: Embedder):
        self._units, self._embedder = units, embedder

    async def embed_memory(self, org_id: UUID, project_id: UUID) -> None:
        """Embeds part of the memory, then hands over to a new job so that other customers get their turn."""
        for _ in range(BATCHES_PER_JOB):
            async with self._units(org_id) as unit:
                waiting = await unit.store.without_embedding(project_id, EMBED_AT_ONCE)
            if not waiting:
                break
            vectors = await self._embedder.embed([source for _, source in waiting])
            async with self._units(org_id) as unit:
                keys = (key for key, _ in waiting)
                await unit.store.save_embeddings(dict(zip(keys, vectors, strict=True)))
        async with self._units(org_id) as unit:
            project = await unit.store.project(project_id, lock=True)
            if project and not await unit.store.stop_embedding(project_id, if_done=True):
                await unit.jobs.add(EMBED_JOB, {"project_id": str(project_id)}, org_id)

    async def give_up_memory(self, org_id: UUID, project_id: UUID) -> None:
        """The next change of the memory starts a new job."""
        async with self._units(org_id) as unit:
            await unit.store.stop_embedding(project_id, if_done=False)

    async def embed_text(self, org_id: UUID, text: str) -> None:
        [vector] = await self._embedder.embed([text])
        async with self._units(org_id) as unit:
            await unit.store.save_text_vector(text, vector)

    async def give_up_text(self, org_id: UUID, text: str) -> None:
        async with self._units(org_id) as unit:
            await unit.store.forget_unfinished_vector(text)
