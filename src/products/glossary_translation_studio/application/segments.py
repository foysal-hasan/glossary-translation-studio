"""Translating, submitting and reviewing one segment. Two people agree before a translation enters the memory."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput
from products.glossary_translation_studio.domain.projects import Change, Segment, Status, edited, submitted
from products.glossary_translation_studio.domain.quality import Issue, Term, check, errors_in, terms_in

from .meaning import prepare_meaning
from .ports import HistoryEntry, StudioStore, StudioUnits
from .storage import check_room, need_document, need_project, need_segment

HISTORY = 100


@dataclass(frozen=True)
class SegmentView:
    segment: Segment
    issues: Sequence[Issue]
    terms: Sequence[Term]


class Segments:
    def __init__(self, units: StudioUnits):
        self._units = units

    async def page(
        self, org_id: UUID, document_id: UUID, status: Status | None, after: int, limit: int
    ) -> list[SegmentView]:
        async with self._units(org_id) as unit:
            document = await need_document(unit.store, document_id)
            segments = await unit.store.segments(document_id, status, after, limit)
            terms, lang = await _rules(unit.store, document.project_id)
        return await asyncio.to_thread(lambda: [_view(s, terms, lang) for s in segments])

    async def history(self, org_id: UUID, segment_id: UUID) -> list[HistoryEntry]:
        async with self._units(org_id) as unit:
            await need_segment(unit.store, segment_id)
            return await unit.store.history(segment_id, HISTORY)

    async def save(self, org_id: UUID, segment_id: UUID, version: int, target: str, actor: str) -> SegmentView:
        async with self._units(org_id) as unit:
            segment = await need_segment(unit.store, segment_id)
            return await _change(unit.store, segment, version, edited(segment, target, actor), actor)

    async def submit(self, org_id: UUID, segment_id: UUID, version: int, override: str, actor: str) -> SegmentView:
        async with self._units(org_id) as unit:
            segment = await need_segment(unit.store, segment_id)
            segment.check_submittable()
            await _check_quality(unit.store, segment, override)
            return await _change(unit.store, segment, version, submitted(segment, override, actor), actor)

    async def approve(self, org_id: UUID, segment_id: UUID, version: int, override: str, actor: str) -> SegmentView:
        """The approval and the entry in the memory are saved together."""
        async with self._units(org_id) as unit:
            await unit.store.lock_storage()
            segment = await need_segment(unit.store, segment_id)
            segment.check_reviewable(actor)
            await _check_quality(unit.store, segment, override)
            change = Change.of(segment, "approved", status=Status.APPROVED, reviewer=actor, comment=override)
            view = await _change(unit.store, segment, version, change, actor)
            await unit.store.remember(segment.project_id, [(segment.source, segment.target)], "approved", actor)
            await check_room(unit.store)
            await prepare_meaning(unit, org_id, await need_project(unit.store, segment.project_id))
            return view

    async def request_changes(
        self, org_id: UUID, segment_id: UUID, version: int, comment: str, actor: str
    ) -> SegmentView:
        if not comment:
            raise InvalidInput("Say what should change.")
        async with self._units(org_id) as unit:
            segment = await need_segment(unit.store, segment_id)
            segment.check_reviewable(actor)
            change = Change.of(
                segment, "changes requested", status=Status.CHANGES_REQUESTED, reviewer=actor, comment=comment
            )
            return await _change(unit.store, segment, version, change, actor)


async def _rules(store: StudioStore, project_id: UUID) -> tuple[list[Term], str]:
    return await store.terms(project_id), (await need_project(store, project_id)).target_lang


async def _check_quality(store: StudioStore, segment: Segment, override: str) -> None:
    terms, lang = await _rules(store, segment.project_id)
    problems = errors_in(await asyncio.to_thread(check, segment.source, segment.target, terms, lang))
    if problems and (not override or not segment.target.strip()):
        raise InvalidInput("Fix these problems, or give a reason to override: " + " ".join(problems))


async def _change(store: StudioStore, segment: Segment, version: int, change: Change, actor: str) -> SegmentView:
    if not await store.change(segment, version, change, actor):
        raise Conflict("Someone else changed this segment. Load it again before you go on.")
    terms, lang = await _rules(store, segment.project_id)
    changed = await need_segment(store, segment.id)
    return await asyncio.to_thread(_view, changed, terms, lang)


def _view(segment: Segment, terms: Sequence[Term], lang: str) -> SegmentView:
    issues = check(segment.source, segment.target, terms, lang) if segment.target else []
    return SegmentView(segment, issues, terms_in(segment.source, terms))
