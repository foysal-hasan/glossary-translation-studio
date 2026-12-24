"""Projects, their glossaries and their quality figures."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Row
from foundation.infrastructure.organization_store import OrganizationStore
from products.glossary_translation_studio.application.ports import Figures, SavedTerm
from products.glossary_translation_studio.domain.projects import Project, Work
from products.glossary_translation_studio.domain.quality import Term

PROJECT = """id, name, source_lang, target_lang, import_status, import_run, import_result, import_error, created_by,
    created_at"""


class PostgresProjects(OrganizationStore):
    async def add_project(self, name: str, source_lang: str, target_lang: str, actor: str) -> UUID:
        row = await self._one(
            """INSERT INTO glossary_translation_studio_projects (org_id, name, source_lang, target_lang, created_by)
               VALUES (%(org)s, %(name)s, %(source)s, %(target)s, %(actor)s) RETURNING id""",
            name=name, source=source_lang, target=target_lang, actor=actor,
        )
        assert row is not None  # noqa: S101
        return row["id"]

    async def project(self, project_id: UUID, *, lock: bool = False) -> Project | None:
        row = await self._one(
            f"""SELECT {PROJECT} FROM glossary_translation_studio_projects
                WHERE org_id = %(org)s AND id = %(id)s {"FOR UPDATE" if lock else ""}""",  # noqa: S608
            id=project_id,
        )
        return _project(row) if row else None

    async def projects(self, before: UUID | None, limit: int) -> list[Project]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT {PROJECT} FROM glossary_translation_studio_projects WHERE org_id = %(org)s{older}
                ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [_project(r) for r in rows]

    async def project_count(self) -> int:
        row = await self._one("SELECT count(*) AS n FROM glossary_translation_studio_projects WHERE org_id = %(org)s")
        return row["n"] if row else 0

    async def delete_project(self, project_id: UUID) -> bool:
        return await self._changed(
            "DELETE FROM glossary_translation_studio_projects WHERE org_id = %(org)s AND id = %(id)s", id=project_id
        )

    async def save_terms(self, project_id: UUID, terms: Sequence[Term], actor: str) -> None:
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                """INSERT INTO glossary_translation_studio_terms
                     (org_id, project_id, source, target, forbidden, note, updated_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (project_id, lower(source)) DO UPDATE SET source = EXCLUDED.source,
                     target = EXCLUDED.target, forbidden = EXCLUDED.forbidden, note = EXCLUDED.note,
                     updated_by = EXCLUDED.updated_by, updated_at = now()""",
                [(self._org, project_id, t.source, t.target, list(t.forbidden), t.note, actor) for t in terms],
            )

    async def terms(self, project_id: UUID) -> list[Term]:
        rows = await self._all(
            """SELECT source, target, forbidden, note FROM glossary_translation_studio_terms
               WHERE org_id = %(org)s AND project_id = %(id)s ORDER BY source""",
            id=project_id,
        )
        return [_term(r) for r in rows]

    async def term_count(self, project_id: UUID) -> int:
        row = await self._one(
            """SELECT count(*) AS n FROM glossary_translation_studio_terms
               WHERE org_id = %(org)s AND project_id = %(id)s""",
            id=project_id,
        )
        return row["n"] if row else 0

    async def term_page(self, project_id: UUID, before: UUID | None, limit: int) -> list[SavedTerm]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT id, source, target, forbidden, note FROM glossary_translation_studio_terms
                WHERE org_id = %(org)s AND project_id = %(project)s{older}
                ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            project=project_id, before=before, limit=limit,
        )
        return [SavedTerm(r["id"], _term(r)) for r in rows]

    async def delete_term(self, project_id: UUID, term_id: UUID) -> bool:
        return await self._changed(
            """DELETE FROM glossary_translation_studio_terms
               WHERE org_id = %(org)s AND project_id = %(project)s AND id = %(id)s""",
            project=project_id, id=term_id,
        )

    async def figures(self, project_id: UUID) -> Figures | None:
        row = await self._one(
            """SELECT figures_status, figures_run, figures, figures_error, figures_at
               FROM glossary_translation_studio_projects WHERE org_id = %(org)s AND id = %(id)s""",
            id=project_id,
        )
        if row is None:
            return None
        return Figures(
            Work(row["figures_status"]), row["figures_run"], row["figures"], row["figures_error"], row["figures_at"]
        )

    async def start_figures(self, project_id: UUID) -> int | None:
        row = await self._one(
            """UPDATE glossary_translation_studio_projects
               SET figures_status = 'working', figures_run = figures_run + 1, figures_error = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND figures_status <> 'working' RETURNING figures_run""",
            id=project_id,
        )
        return row["figures_run"] if row else None

    async def finish_figures(
        self, project_id: UUID, run: int, result: Mapping[str, Any] | None, error: str | None
    ) -> bool:
        return await self._changed(
            """UPDATE glossary_translation_studio_projects SET figures_status = %(status)s,
                 figures = coalesce(%(result)s, figures), figures_error = %(error)s,
                 figures_at = CASE WHEN %(status)s = 'ready' THEN now() ELSE figures_at END
               WHERE org_id = %(org)s AND id = %(id)s AND figures_run = %(run)s AND figures_status = 'working'""",
            id=project_id, run=run, status="failed" if error else "ready", error=error,
            result=None if result is None else Jsonb(dict(result)),
        )

    async def segment_characters(self, project_id: UUID) -> int:
        row = await self._one(
            """SELECT coalesce(sum(length(source) + length(target) + length(suggestion)), 0)::bigint AS n
               FROM glossary_translation_studio_segments WHERE org_id = %(org)s AND project_id = %(id)s""",
            id=project_id,
        )
        return row["n"] if row else 0

    async def measured_segments(self, project_id: UUID) -> list[dict[str, str]]:
        return await self._all(
            """SELECT source, target, status, origin, suggestion FROM glossary_translation_studio_segments
               WHERE org_id = %(org)s AND project_id = %(id)s ORDER BY id""",
            id=project_id,
        )


def _project(row: Row) -> Project:
    values: Row = row | {"import_status": Work(row["import_status"])}
    return Project(**values)


def _term(row: Row) -> Term:
    return Term(row["source"], row["target"], tuple(row["forbidden"]), row["note"])
