"""Storage the studio needs. Each unit of work belongs to one organization."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from foundation.application.ports import JobQueue
from products.glossary_translation_studio.domain.projects import (
    Change,
    Document,
    Project,
    Segment,
    Status,
    Task,
    Work,
)
from products.glossary_translation_studio.domain.quality import Term
from products.glossary_translation_studio.domain.segmenter import Piece

type Pair = tuple[str, str]  # A source and its translation.


@dataclass(frozen=True)
class SavedTerm:
    id: UUID
    term: Term


@dataclass(frozen=True)
class Entry:
    """One entry of the translation memory."""

    id: UUID
    source: str
    target: str
    origin: str
    created_by: str
    updated_at: datetime


@dataclass(frozen=True)
class HistoryEntry:
    created_at: datetime
    actor: str
    action: str
    target: str
    comment: str


@dataclass(frozen=True)
class Figures:
    status: Work
    run: int
    result: Mapping[str, Any] | None
    error: str | None
    updated_at: datetime | None


class ProjectStore(Protocol):
    async def add_project(self, name: str, source_lang: str, target_lang: str, actor: str) -> UUID: ...
    async def project(self, project_id: UUID, *, lock: bool = False) -> Project | None: ...
    async def projects(self, before: UUID | None, limit: int) -> list[Project]: ...
    async def project_count(self) -> int: ...
    async def delete_project(self, project_id: UUID) -> bool: ...

    async def save_terms(self, project_id: UUID, terms: Sequence[Term], actor: str) -> None:
        """Adds terms, or replaces those with the same source."""

    async def terms(self, project_id: UUID) -> list[Term]: ...
    async def term_count(self, project_id: UUID) -> int: ...
    async def term_page(self, project_id: UUID, before: UUID | None, limit: int) -> list[SavedTerm]: ...
    async def delete_term(self, project_id: UUID, term_id: UUID) -> bool: ...

    async def figures(self, project_id: UUID) -> Figures | None: ...
    async def start_figures(self, project_id: UUID) -> int | None:
        """The new run number, or None if they are being worked out already."""

    async def finish_figures(
        self, project_id: UUID, run: int, result: Mapping[str, Any] | None, error: str | None
    ) -> bool: ...
    async def segment_characters(self, project_id: UUID) -> int: ...
    async def measured_segments(self, project_id: UUID) -> list[dict[str, str]]: ...


class MemoryStore(Protocol):
    async def remember(self, project_id: UUID, pairs: Sequence[Pair], origin: str, actor: str) -> None:
        """One translation for each source: the latest replaces the earlier one."""

    async def entries(self, project_id: UUID, before: UUID | None, limit: int) -> list[Entry]: ...
    async def all_pairs(self, project_id: UUID) -> list[Pair]: ...
    async def delete_entry(self, project_id: UUID, entry_id: UUID) -> bool: ...

    async def exact(self, project_id: UUID, sources: Collection[str]) -> dict[str, UUID]: ...
    async def tokens(self, project_id: UUID, shortest: int, longest: int) -> list[tuple[UUID, list[str]]]:
        """The newest entry first. Sizes are numbers of tokens."""

    async def pairs(self, ids: Collection[UUID]) -> dict[UUID, Pair]: ...

    async def start_import(self, project_id: UUID, text: str) -> int | None:
        """The new run number, or None while another file is being imported."""

    async def pending_import(self, project_id: UUID, run: int) -> str | None: ...
    async def finish_import(
        self, project_id: UUID, run: int, result: Mapping[str, Any], error: str | None
    ) -> bool:
        """Only while this run is being imported."""

    async def start_embedding(self, project_id: UUID) -> bool:
        """Whether a new job is needed. Call it after every change of the memory."""

    async def without_embedding(self, project_id: UUID, limit: int) -> list[tuple[UUID, str]]: ...
    async def save_embeddings(self, embeddings: Mapping[UUID, list[float]]) -> None: ...
    async def stop_embedding(self, project_id: UUID, *, if_done: bool) -> bool: ...
    async def nearest(self, project_id: UUID, vector: Any, limit: int) -> dict[UUID, float]: ...

    async def text_vector(self, text: str) -> Any | None: ...
    async def want_text_vector(self, text: str) -> bool:
        """Whether a new job is needed for this text."""

    async def save_text_vector(self, text: str, vector: list[float]) -> None: ...
    async def forget_unfinished_vector(self, text: str) -> None: ...


class DocumentStore(Protocol):
    async def add_document(
        self, project_id: UUID, name: str, pieces: Sequence[Piece], tail: str, actor: str
    ) -> UUID: ...
    async def document(self, document_id: UUID, *, lock: bool = False) -> Document | None: ...
    async def documents(self, project_id: UUID, before: UUID | None, limit: int) -> list[Document]: ...
    async def delete_document(self, document_id: UUID) -> bool: ...
    async def layout(self, document_id: UUID) -> tuple[list[tuple[Piece, str, Status]], str]:
        """Each sentence with its translation and status, and the white space at the end."""

    async def segments(
        self, document_id: UUID, status: Status | None, after: int, limit: int
    ) -> list[Segment]: ...
    async def waiting_segments(self, document_id: UUID, after: int, limit: int) -> list[Segment]:
        """Segments that nobody has translated."""

    async def segment(self, segment_id: UUID) -> Segment | None: ...
    async def history(self, segment_id: UUID, limit: int) -> list[HistoryEntry]: ...

    async def change(self, segment: Segment, version: int, change: Change, actor: str) -> bool:
        """Only if nobody changed the segment since this version. Adds to its history."""

    async def start_task(self, document_id: UUID, task: Task) -> int | None:
        """The new run number, or None if the document is being worked on."""

    async def advance_task(self, document_id: UUID, after: int, result: Mapping[str, Any]) -> None:
        """Call it with the document locked, after checking that its task is still the same."""

    async def finish_task(self, document_id: UUID, run: int, error: str | None = None) -> bool:
        """Only if this run is still the current one."""


class StudioStore(ProjectStore, MemoryStore, DocumentStore, Protocol):
    async def plan(self) -> str: ...
    async def lock_storage(self) -> None: ...
    async def stored_items(self) -> int:
        """Segments and memory entries of the whole organization."""


class StudioUnit(Protocol):
    @property
    def store(self) -> StudioStore: ...
    @property
    def jobs(self) -> JobQueue: ...


class StudioUnits(Protocol):
    def __call__(self, org_id: UUID) -> AbstractAsyncContextManager[StudioUnit]: ...


class Isolated(Protocol):
    """Work on hostile or very large input. Raises InvalidInput if it needs too much time or memory."""

    async def read_tmx(self, text: str, source_lang: str, target_lang: str) -> tuple[list[Pair], int]:
        """The pairs, and how many were too long to keep."""

    async def measure(self, segments: Sequence[dict[str, str]], terms: Sequence[Term], lang: str) -> dict[str, Any]: ...
