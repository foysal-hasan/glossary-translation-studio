"""Connects the parts of the translation studio and hands them to the service."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.documents import FILL_JOB, Documents
from .application.drafting import DRAFT_JOB, PRODUCT, Drafting
from .application.meaning import EMBED_JOB, TEXT_JOB, Embedding
from .application.memory import IMPORT_JOB, Memory
from .application.projects import FIGURES_JOB, Projects
from .application.segments import Segments
from .infrastructure.isolated import ChildProcess
from .infrastructure.store import PostgresStudioUnits

SAMPLE = Path(__file__).parent / "data" / "sample.json"


def create(services: Services) -> ProductModule:
    units, isolated = PostgresStudioUnits(services.database), ChildProcess()
    projects = Projects(units, isolated, json.loads(SAMPLE.read_text(encoding="utf-8")))
    memory, documents, segments = Memory(units, isolated), Documents(units), Segments(units)
    drafting, embedding = Drafting(units, services.model), Embedding(units, services.embedder)

    async def import_tmx(job: Job) -> None:
        await memory.run_import(_org(job), _project(job), job.payload["run"], job.payload["actor"])

    async def import_failed(job: Job) -> None:
        await memory.fail_import(_org(job), _project(job), job.payload["run"])

    async def embed(job: Job) -> None:
        await embedding.embed_memory(_org(job), _project(job))

    async def embed_failed(job: Job) -> None:
        await embedding.give_up_memory(_org(job), _project(job))

    async def embed_text(job: Job) -> None:
        await embedding.embed_text(_org(job), job.payload["text"])

    async def embed_text_failed(job: Job) -> None:
        await embedding.give_up_text(_org(job), job.payload["text"])

    async def figures(job: Job) -> None:
        await projects.work_out_figures(_org(job), _project(job), job.payload["run"])

    async def figures_failed(job: Job) -> None:
        await projects.give_up_figures(_org(job), _project(job), job.payload["run"])

    async def fill(job: Job) -> None:
        run, after = job.payload["run"], job.payload["after"]
        minimum, actor = job.payload["minimum"], job.payload["actor"]
        await documents.fill(_org(job), _document(job), run, after, minimum, actor)

    async def draft(job: Job) -> None:
        run, after = job.payload["run"], job.payload["after"]
        await drafting.draft(_org(job), _document(job), run, after, job.payload["left"], job.payload["actor"])

    async def task_failed(job: Job) -> None:
        await documents.give_up(_org(job), _document(job), job.payload["run"])

    return ProductModule(
        slug=PRODUCT,
        name="Glossary translation studio",
        summary="Translate as a team with one glossary, a memory of approved sentences and a second pair of eyes.",
        router=build_router(projects, memory, documents, drafting, segments),
        jobs={
            IMPORT_JOB: import_tmx, EMBED_JOB: embed, TEXT_JOB: embed_text, FIGURES_JOB: figures, FILL_JOB: fill,
            DRAFT_JOB: draft,
        },
        failed_jobs={
            IMPORT_JOB: import_failed, EMBED_JOB: embed_failed, TEXT_JOB: embed_text_failed,
            FIGURES_JOB: figures_failed, FILL_JOB: task_failed, DRAFT_JOB: task_failed,
        },
    )


def _org(job: Job) -> UUID:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id


def _project(job: Job) -> UUID:
    return UUID(job.payload["project_id"])


def _document(job: Job) -> UUID:
    return UUID(job.payload["document_id"])
