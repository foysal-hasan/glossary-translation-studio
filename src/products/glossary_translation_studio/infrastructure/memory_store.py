"""The translation memory. Each entry keeps its tokens, so a search does not have to split every text again."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping, Sequence
from typing import Any
from uuid import UUID

from pgvector import Vector
from psycopg.types.json import Jsonb

from foundation.infrastructure.organization_store import OrganizationStore
from products.glossary_translation_studio.application.ports import Entry, Pair
from products.glossary_translation_studio.domain.matching import tokenize

SEPARATOR = "\x1f"
MAX_VECTORS = 5000


class PostgresMemory(OrganizationStore):
    async def remember(self, project_id: UUID, pairs: Sequence[Pair], origin: str, actor: str) -> None:
        rows = []
        for source, target in pairs:
            tokens = [t.replace(SEPARATOR, " ") for t in tokenize(source)]
            row = (self._org, project_id, source, target, origin, actor, len(tokens), SEPARATOR.join(tokens))
            rows.append(row)
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                """INSERT INTO glossary_translation_studio_memory
                     (org_id, project_id, source, target, origin, created_by, size, tokens)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (project_id, md5(source)) DO UPDATE SET target = EXCLUDED.target,
                     origin = EXCLUDED.origin, created_by = EXCLUDED.created_by, updated_at = now()""",
                rows,
            )

    async def entries(self, project_id: UUID, before: UUID | None, limit: int) -> list[Entry]:
        older = " AND id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT id, source, target, origin, created_by, updated_at FROM glossary_translation_studio_memory
                WHERE org_id = %(org)s AND project_id = %(project)s{older}
                ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            project=project_id, before=before, limit=limit,
        )
        return [Entry(**r) for r in rows]

    async def all_pairs(self, project_id: UUID) -> list[Pair]:
        rows = await self._all(
            """SELECT source, target FROM glossary_translation_studio_memory
               WHERE org_id = %(org)s AND project_id = %(project)s ORDER BY id""",
            project=project_id,
        )
        return [(r["source"], r["target"]) for r in rows]

    async def delete_entry(self, project_id: UUID, entry_id: UUID) -> bool:
        return await self._changed(
            """DELETE FROM glossary_translation_studio_memory
               WHERE org_id = %(org)s AND project_id = %(project)s AND id = %(id)s""",
            project=project_id, id=entry_id,
        )

    async def exact(self, project_id: UUID, sources: Collection[str]) -> dict[str, UUID]:
        rows = await self._all(
            """SELECT id, source FROM glossary_translation_studio_memory
               WHERE org_id = %(org)s AND project_id = %(project)s
                 AND md5(source) = ANY(ARRAY(SELECT md5(s) FROM unnest(%(sources)s::text[]) s))
                 AND source = ANY(%(sources)s::text[])""",
            project=project_id, sources=list(sources),
        )
        return {r["source"]: r["id"] for r in rows}

    async def tokens(self, project_id: UUID, shortest: int, longest: int) -> list[tuple[UUID, list[str]]]:
        rows = await self._all(
            """SELECT id, tokens FROM glossary_translation_studio_memory
               WHERE org_id = %(org)s AND project_id = %(project)s AND size BETWEEN %(shortest)s AND %(longest)s
               ORDER BY updated_at DESC, id DESC""",
            project=project_id, shortest=max(1, shortest), longest=longest,
        )
        return [(r["id"], r["tokens"].split(SEPARATOR)) for r in rows]

    async def pairs(self, ids: Collection[UUID]) -> dict[UUID, Pair]:
        rows = await self._all(
            """SELECT id, source, target FROM glossary_translation_studio_memory
               WHERE org_id = %(org)s AND id = ANY(%(ids)s::uuid[])""",
            ids=list(ids),
        )
        return {r["id"]: (r["source"], r["target"]) for r in rows}

    async def start_import(self, project_id: UUID, text: str) -> int | None:
        row = await self._one(
            """UPDATE glossary_translation_studio_projects
               SET upload = %(text)s, import_status = 'working', import_run = import_run + 1, import_error = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND import_status <> 'working' RETURNING import_run""",
            id=project_id, text=text,
        )
        return row["import_run"] if row else None

    async def pending_import(self, project_id: UUID, run: int) -> str | None:
        row = await self._one(
            """SELECT upload FROM glossary_translation_studio_projects
               WHERE org_id = %(org)s AND id = %(id)s AND import_run = %(run)s AND import_status = 'working'""",
            id=project_id, run=run,
        )
        return row["upload"] if row else None

    async def finish_import(self, project_id: UUID, run: int, result: Mapping[str, Any], error: str | None) -> bool:
        return await self._changed(
            """UPDATE glossary_translation_studio_projects SET upload = NULL, import_status = %(status)s,
                 import_result = %(result)s, import_error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND import_run = %(run)s AND import_status = 'working'""",
            id=project_id, run=run, status="failed" if error else "ready", result=Jsonb(dict(result)), error=error,
        )

    # Embeddings of the memory

    async def start_embedding(self, project_id: UUID) -> bool:
        # The lock makes this wait for a job that is about to stop, so that no entry is left out.
        await self._one(
            """SELECT id FROM glossary_translation_studio_projects WHERE org_id = %(org)s AND id = %(id)s
               FOR UPDATE""",
            id=project_id,
        )
        return await self._changed(
            """UPDATE glossary_translation_studio_projects SET embedding = true
               WHERE org_id = %(org)s AND id = %(id)s AND NOT embedding AND EXISTS (
                 SELECT FROM glossary_translation_studio_memory
                 WHERE org_id = %(org)s AND project_id = %(id)s AND embedding IS NULL)""",
            id=project_id,
        )

    async def stop_embedding(self, project_id: UUID, *, if_done: bool) -> bool:
        return await self._changed(
            """UPDATE glossary_translation_studio_projects SET embedding = false
               WHERE org_id = %(org)s AND id = %(id)s AND NOT (%(if_done)s AND EXISTS (
                 SELECT FROM glossary_translation_studio_memory
                 WHERE org_id = %(org)s AND project_id = %(id)s AND embedding IS NULL))""",
            id=project_id, if_done=if_done,
        )

    async def without_embedding(self, project_id: UUID, limit: int) -> list[tuple[UUID, str]]:
        rows = await self._all(
            """SELECT id, source FROM glossary_translation_studio_memory
               WHERE org_id = %(org)s AND project_id = %(project)s AND embedding IS NULL ORDER BY id LIMIT %(limit)s""",
            project=project_id, limit=limit,
        )
        return [(r["id"], r["source"]) for r in rows]

    async def save_embeddings(self, embeddings: Mapping[UUID, list[float]]) -> None:
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                "UPDATE glossary_translation_studio_memory SET embedding = %s WHERE org_id = %s AND id = %s",
                [(Vector(v), self._org, key) for key, v in embeddings.items()],
            )

    async def nearest(self, project_id: UUID, vector: Any, limit: int) -> dict[UUID, float]:
        # Plans limit the entries of an organization, so an exact scan is fast and never misses the best ones.
        rows = await self._all(
            """SELECT id, 1 - (embedding <=> %(vector)s) AS similarity FROM glossary_translation_studio_memory
               WHERE org_id = %(org)s AND project_id = %(project)s AND embedding IS NOT NULL
               ORDER BY embedding <=> %(vector)s LIMIT %(limit)s""",
            project=project_id, vector=vector, limit=limit,
        )
        return {r["id"]: r["similarity"] for r in rows}

    # Embeddings of texts that people look up

    async def text_vector(self, text: str) -> Any | None:
        row = await self._one(
            """SELECT embedding, used_at < now() - interval '1 day' AS resting
               FROM glossary_translation_studio_vectors WHERE org_id = %(org)s AND hash = %(hash)s""",
            hash=_hash(text),
        )
        if row and row["resting"]:
            await self._changed(
                """UPDATE glossary_translation_studio_vectors SET used_at = now()
                   WHERE org_id = %(org)s AND hash = %(hash)s""",
                hash=_hash(text),
            )
        return row["embedding"] if row else None

    async def want_text_vector(self, text: str) -> bool:
        return await self._changed(
            """INSERT INTO glossary_translation_studio_vectors (org_id, hash) VALUES (%(org)s, %(hash)s)
               ON CONFLICT DO NOTHING""",
            hash=_hash(text),
        )

    async def save_text_vector(self, text: str, vector: list[float]) -> None:
        await self._changed(
            """INSERT INTO glossary_translation_studio_vectors (org_id, hash, embedding)
               VALUES (%(org)s, %(hash)s, %(vector)s)
               ON CONFLICT (org_id, hash) DO UPDATE SET embedding = EXCLUDED.embedding, used_at = now()""",
            hash=_hash(text), vector=Vector(vector),
        )
        await self._changed(
            """DELETE FROM glossary_translation_studio_vectors WHERE org_id = %(org)s AND hash IN
                 (SELECT hash FROM glossary_translation_studio_vectors WHERE org_id = %(org)s
                  ORDER BY used_at DESC OFFSET %(keep)s)""",
            keep=MAX_VECTORS,
        )

    async def forget_unfinished_vector(self, text: str) -> None:
        await self._changed(
            """DELETE FROM glossary_translation_studio_vectors
               WHERE org_id = %(org)s AND hash = %(hash)s AND embedding IS NULL""",
            hash=_hash(text),
        )


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
