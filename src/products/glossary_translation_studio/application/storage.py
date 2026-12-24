"""What every use case checks: that a thing exists, and that the plan has room."""

from __future__ import annotations

from uuid import UUID

from foundation.domain.errors import LimitReached, NotFound
from foundation.domain.plans import PLANS
from products.glossary_translation_studio.domain.projects import Document, Project, Segment

from .ports import StudioStore


async def need_project(store: StudioStore, project_id: UUID, *, lock: bool = False) -> Project:
    project = await store.project(project_id, lock=lock)
    if project is None:
        raise NotFound("There is no such project.")
    return project


async def need_document(store: StudioStore, document_id: UUID) -> Document:
    document = await store.document(document_id)
    if document is None:
        raise NotFound("There is no such document.")
    return document


async def need_segment(store: StudioStore, segment_id: UUID) -> Segment:
    segment = await store.segment(segment_id)
    if segment is None:
        raise NotFound("There is no such segment.")
    return segment


async def check_room(store: StudioStore) -> None:
    """Call it after adding, in the same transaction and under `lock_storage`: an error takes everything back."""
    limit = PLANS[await store.plan()].storage_items
    if await store.stored_items() > limit:
        raise LimitReached(
            f"Your plan keeps {limit:,} segments and memory entries together. Delete documents or entries, or upgrade."
        )
