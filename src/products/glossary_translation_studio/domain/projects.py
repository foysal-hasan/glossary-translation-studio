"""Projects, documents and segments, and who may do what with a segment."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from foundation.domain.errors import Conflict

MAX_SEGMENTS, MAX_TARGET = 5000, 6000
PROGRAM = "api key"  # The name of every caller without a person behind it.


class Status(StrEnum):
    NEW = "new"
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    CHANGES_REQUESTED = "changes_requested"
    APPROVED = "approved"


class Origin(StrEnum):
    """Where the first version of a translation came from."""

    NONE = ""
    HUMAN = "human"
    AI = "ai"
    MEMORY_EXACT = "memory-exact"
    MEMORY_ADAPTED = "memory-adapted"
    MEMORY_FUZZY = "memory-fuzzy"


class Work(StrEnum):
    NONE = "none"
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


class Task(StrEnum):
    FILL = "fill"
    DRAFT = "draft"


def base_language(code: str) -> str:
    return code.replace("_", "-").lower().split("-")[0]


@dataclass(frozen=True)
class Project:
    id: UUID
    name: str
    source_lang: str
    target_lang: str
    import_status: Work
    import_run: int
    import_result: Mapping[str, Any]
    import_error: str | None
    created_by: str
    created_at: datetime

    @property
    def has_meaning_search(self) -> bool:
        """The embedding model knows English only."""
        return base_language(self.source_lang) == "en"


@dataclass(frozen=True)
class Document:
    id: UUID
    project_id: UUID
    name: str
    segments: int
    approved: int
    waiting: int  # segments without a translation
    task: Task | None
    task_status: Work
    task_run: int
    task_after: int
    task_result: Mapping[str, Any]
    task_error: str | None
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class Segment:
    id: UUID
    document_id: UUID
    project_id: UUID
    position: int
    source: str
    target: str
    status: Status
    origin: Origin
    score: int | None
    suggestion: str
    translator: str
    reviewer: str
    comment: str
    version: int

    def check_submittable(self) -> None:
        if self.status not in (Status.DRAFT, Status.CHANGES_REQUESTED):
            raise Conflict(f"Only a draft can be submitted. This segment is “{self.status}”.")

    def check_reviewable(self, reviewer: str) -> None:
        if self.status is not Status.IN_REVIEW:
            raise Conflict(f"Only a segment in review can be reviewed. This one is “{self.status}”.")
        if self.translator == PROGRAM:
            raise Conflict("A program wrote this text. Somebody must edit and submit it under their own name first.")
        if self.translator.casefold() == reviewer.casefold():
            raise Conflict(
                "A second person must review this segment, because you edited it last. "
                "You can invite people on the account page."
            )


@dataclass(frozen=True)
class Change:
    """What to write to a segment, if it still has the version it was read with."""

    action: str
    status: Status
    target: str
    origin: Origin
    score: int | None
    suggestion: str
    translator: str
    reviewer: str
    comment: str

    @classmethod
    def of(cls, segment: Segment, action: str, **changes: Any) -> Change:
        kept = {
            name: getattr(segment, name)
            for name in ("status", "target", "origin", "score", "suggestion", "translator", "reviewer", "comment")
        }
        return cls(action=action, **(kept | changes))


def edited(segment: Segment, target: str, actor: str) -> Change:
    empty = not target.strip()
    changes: dict[str, Any] = {
        "target": target, "status": Status.NEW if empty else Status.DRAFT, "translator": actor, "reviewer": "",
    }
    if empty or not segment.suggestion:
        changes |= {"origin": Origin.NONE if empty else Origin.HUMAN, "suggestion": "", "score": None}
    action = "reopened and edited" if segment.status is Status.APPROVED else "edited"
    return Change.of(segment, action, **changes)


def submitted(segment: Segment, comment: str, actor: str) -> Change:
    """Text from a program belongs to the person who submits it. Otherwise somebody could write it with an API key
    and approve it as themselves."""
    translator = actor if segment.translator == PROGRAM else segment.translator
    return Change.of(segment, "submitted", status=Status.IN_REVIEW, comment=comment, translator=translator)


def suggested(segment: Segment, target: str, origin: Origin, score: int | None, actor: str) -> Change:
    """A first version from the memory or the AI. A person still has to submit and approve it."""
    action = "drafted by AI" if origin is Origin.AI else f"filled from memory ({score}%)"
    return Change.of(
        segment, action, target=target, suggestion=target, origin=origin, score=score, status=Status.DRAFT,
        translator=actor,
    )
