"""Documents, their segments and the history of each segment."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Row
from foundation.infrastructure.organization_store import OrganizationStore
from products.glossary_translation_studio.application.ports import HistoryEntry
from products.glossary_translation_studio.domain.projects import (
    Change,
    Document,
    Origin,
    Segment,
    Status,
    Task,
    Work,
)
from products.glossary_translation_studio.domain.segmenter import Piece

DOCUMENT = """d.id, d.project_id, d.name, d.task, d.task_status, d.task_run, d.task_after, d.task_result, d.task_error,
    d.created_by, d.created_at, n.segments, n.approved, n.waiting
    FROM glossary_translation_studio_documents d CROSS JOIN LATERAL (
        SELECT count(*) AS segments, count(*) FILTER (WHERE s.status = 'approved') AS approved,
               count(*) FILTER (WHERE s.status = 'new') AS waiting
        FROM glossary_translation_studio_segments s WHERE s.org_id = d.org_id AND s.document_id = d.id) n"""
SEGMENT = """id, document_id, project_id, position, source, target, status, origin, score, suggestion, translator,
    reviewer, comment, version"""


class PostgresDocuments(OrganizationStore):
    async def add_document(
        self, project_id: UUID, name: str, pieces: Sequence[Piece], tail: str, actor: str
    ) -> UUID:
        row = await self._one(
            """INSERT INTO glossary_translation_studio_documents (org_id, project_id, name, tail, created_by)
               VALUES (%(org)s, %(project)s, %(name)s, %(tail)s, %(actor)s) RETURNING id""",
            project=project_id, name=name, tail=tail, actor=actor,
        )
        assert row is not None  # noqa: S101
        await self._changed(
            """INSERT INTO glossary_translation_studio_segments
                 (org_id, project_id, document_id, position, before, source)
               SELECT %(org)s, %(project)s, %(document)s, p.position, p.before, p.source
               FROM unnest(%(before)s::text[], %(sources)s::text[]) WITH ORDINALITY p(before, source, position)
               ORDER BY p.position""",
            project=project_id, document=row["id"], before=[p.before for p in pieces],
            sources=[p.text for p in pieces],
        )
        return row["id"]

    async def document(self, document_id: UUID, *, lock: bool = False) -> Document | None:
        if lock:
            await self._one(
                """SELECT id FROM glossary_translation_studio_documents WHERE org_id = %(org)s AND id = %(id)s
                   FOR UPDATE""",
                id=document_id,
            )
        row = await self._one(
            f"SELECT {DOCUMENT} WHERE d.org_id = %(org)s AND d.id = %(id)s",
            id=document_id,
        )
        return _document(row) if row else None

    async def documents(self, project_id: UUID, before: UUID | None, limit: int) -> list[Document]:
        older = " AND d.id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT {DOCUMENT} WHERE d.org_id = %(org)s AND d.project_id = %(project)s{older}
                ORDER BY d.id DESC LIMIT %(limit)s""",
            project=project_id, before=before, limit=limit,
        )
        return [_document(r) for r in rows]

    async def delete_document(self, document_id: UUID) -> bool:
        return await self._changed(
            "DELETE FROM glossary_translation_studio_documents WHERE org_id = %(org)s AND id = %(id)s", id=document_id
        )

    async def layout(self, document_id: UUID) -> tuple[list[tuple[Piece, str, Status]], str]:
        document = await self._one(
            "SELECT tail FROM glossary_translation_studio_documents WHERE org_id = %(org)s AND id = %(id)s",
            id=document_id,
        )
        rows = await self._all(
            """SELECT before, source, target, status FROM glossary_translation_studio_segments
               WHERE org_id = %(org)s AND document_id = %(id)s ORDER BY position""",
            id=document_id,
        )
        segments = [(Piece(r["before"], r["source"]), r["target"], Status(r["status"])) for r in rows]
        return segments, document["tail"] if document else ""

    async def segments(self, document_id: UUID, status: Status | None, after: int, limit: int) -> list[Segment]:
        rows = await self._all(
            f"""SELECT {SEGMENT} FROM glossary_translation_studio_segments
                WHERE org_id = %(org)s AND document_id = %(id)s AND position > %(after)s
                  {"AND status = %(status)s" if status else ""} ORDER BY position LIMIT %(limit)s""",  # noqa: S608
            id=document_id, status=status.value if status else None, after=after, limit=limit,
        )
        return [_segment(r) for r in rows]

    async def waiting_segments(self, document_id: UUID, after: int, limit: int) -> list[Segment]:
        return await self.segments(document_id, Status.NEW, after, limit)

    async def segment(self, segment_id: UUID) -> Segment | None:
        row = await self._one(
            f"""SELECT {SEGMENT} FROM glossary_translation_studio_segments
                WHERE org_id = %(org)s AND id = %(id)s""",  # noqa: S608
            id=segment_id,
        )
        return _segment(row) if row else None

    async def history(self, segment_id: UUID, limit: int) -> list[HistoryEntry]:
        rows = await self._all(
            """SELECT created_at, actor, action, target, comment FROM glossary_translation_studio_history
               WHERE org_id = %(org)s AND segment_id = %(id)s ORDER BY id DESC LIMIT %(limit)s""",
            id=segment_id, limit=limit,
        )
        return [HistoryEntry(**r) for r in rows]

    async def change(self, segment: Segment, version: int, change: Change, actor: str) -> bool:
        changed = await self._changed(
            """UPDATE glossary_translation_studio_segments SET target = %(target)s, status = %(status)s,
                 origin = %(origin)s, score = %(score)s, suggestion = %(suggestion)s, translator = %(translator)s,
                 reviewer = %(reviewer)s, comment = %(comment)s, version = version + 1
               WHERE org_id = %(org)s AND id = %(id)s AND version = %(version)s AND version = %(read)s""",
            id=segment.id, version=version, read=segment.version, target=change.target, status=change.status.value,
            origin=change.origin.value, score=change.score, suggestion=change.suggestion,
            translator=change.translator, reviewer=change.reviewer, comment=change.comment,
        )
        if changed:
            await self._changed(
                """INSERT INTO glossary_translation_studio_history (org_id, segment_id, actor, action, target, comment)
                   VALUES (%(org)s, %(id)s, %(actor)s, %(action)s, %(target)s, %(comment)s)""",
                id=segment.id, actor=actor, action=change.action, target=change.target, comment=change.comment,
            )
        return changed

    async def start_task(self, document_id: UUID, task: Task) -> int | None:
        row = await self._one(
            """UPDATE glossary_translation_studio_documents
               SET task = %(task)s, task_status = 'working', task_run = task_run + 1, task_after = 0,
                 task_result = '{}', task_error = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND task_status <> 'working' RETURNING task_run""",
            id=document_id, task=task.value,
        )
        return row["task_run"] if row else None

    async def advance_task(self, document_id: UUID, after: int, result: Mapping[str, Any]) -> None:
        await self._changed(
            """UPDATE glossary_translation_studio_documents SET task_after = %(after)s, task_result = %(result)s
               WHERE org_id = %(org)s AND id = %(id)s""",
            id=document_id, after=after, result=Jsonb(dict(result)),
        )

    async def finish_task(self, document_id: UUID, run: int, error: str | None = None) -> bool:
        return await self._changed(
            """UPDATE glossary_translation_studio_documents SET task_status = %(status)s, task_error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND task_run = %(run)s AND task_status = 'working'""",
            id=document_id, run=run, status="failed" if error else "ready", error=error,
        )


def _document(row: Row) -> Document:
    values: Row = row | {
        "task": Task(row["task"]) if row["task"] else None, "task_status": Work(row["task_status"]),
    }
    return Document(**values)


def _segment(row: Row) -> Segment:
    values: Row = row | {"status": Status(row["status"]), "origin": Origin(row["origin"])}
    return Segment(**values)
