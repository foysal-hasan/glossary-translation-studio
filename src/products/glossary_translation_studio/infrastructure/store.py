"""The studio's storage in Postgres. Row-level security limits every query to one organization, and every
query names it. Each part of the storage has its own file; this one joins them."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from foundation.infrastructure.database import Database
from foundation.infrastructure.jobs import PostgresJobs

from .document_store import PostgresDocuments
from .memory_store import PostgresMemory
from .project_store import PostgresProjects


class PostgresStudio(PostgresProjects, PostgresMemory, PostgresDocuments):
    async def lock_storage(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('translation_studio:' || %(org)s::text, 0))")

    async def stored_items(self) -> int:
        row = await self._one(
            """SELECT (SELECT count(*) FROM glossary_translation_studio_segments WHERE org_id = %(org)s)
                    + (SELECT count(*) FROM glossary_translation_studio_memory WHERE org_id = %(org)s) AS n"""
        )
        return row["n"] if row else 0


@dataclass(frozen=True)
class StudioSession:
    store: PostgresStudio
    jobs: PostgresJobs


class PostgresStudioUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, org_id: UUID) -> AsyncIterator[StudioSession]:
        async with self._database.transaction(org_id) as connection:
            yield StudioSession(PostgresStudio(connection, org_id), PostgresJobs(connection))
