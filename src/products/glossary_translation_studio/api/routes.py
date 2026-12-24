"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from foundation.api.dependencies import PrincipalDep
from products.glossary_translation_studio.application.documents import Documents
from products.glossary_translation_studio.application.drafting import Drafting
from products.glossary_translation_studio.application.memory import Memory
from products.glossary_translation_studio.application.projects import Projects
from products.glossary_translation_studio.application.segments import Segments
from products.glossary_translation_studio.domain.projects import Status

from .schemas import (
    ChangeRequest,
    Decision,
    DocumentIn,
    DocumentOut,
    DraftIn,
    Edit,
    EntryOut,
    ExportOut,
    FiguresOut,
    FillIn,
    GlossaryIn,
    HistoryOut,
    Imported,
    MatchesOut,
    ProjectIn,
    ProjectOut,
    SegmentOut,
    TermIn,
    TermOut,
    TmxIn,
)

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="Return items older than this id")]
After = Annotated[int, Query(ge=0, le=1_000_000, description="Return segments after this position")]
Search = Annotated[str, Query(min_length=1, max_length=2000, pattern=r"^[^\x00]*\S[^\x00]*$")]


def build_router(
    projects: Projects, memory: Memory, documents: Documents, drafting: Drafting, segments: Segments
) -> APIRouter:
    router = APIRouter(tags=["Glossary translation studio"])
    _project_routes(router, projects)
    _memory_routes(router, memory)
    _document_routes(router, documents, drafting)
    _segment_routes(router, segments, memory)
    return router


def _project_routes(router: APIRouter, projects: Projects) -> None:
    @router.get("/projects")
    async def list_projects(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[ProjectOut]:
        return [ProjectOut.model_validate(p) for p in await projects.page(who.org_id, before, limit)]

    @router.post("/projects", status_code=201)
    async def add_project(body: ProjectIn, who: PrincipalDep) -> ProjectOut:
        """One pair of languages with its glossary, translation memory and documents."""
        project = await projects.add(who.org_id, body.name, body.source_lang, body.target_lang, who.actor)
        return ProjectOut.model_validate(project)

    @router.post("/projects/sample", status_code=201)
    async def add_sample(who: PrincipalDep) -> ProjectOut:
        """A project of an invented bank, to try the product with."""
        return ProjectOut.model_validate(await projects.add_sample(who.org_id, who.actor))

    @router.get("/projects/{project_id}")
    async def get_project(project_id: UUID, who: PrincipalDep) -> ProjectOut:
        return ProjectOut.model_validate(await projects.get(who.org_id, project_id))

    @router.delete("/projects/{project_id}", status_code=204)
    async def delete_project(project_id: UUID, who: PrincipalDep) -> None:
        await projects.delete(who.org_id, project_id)

    @router.get("/projects/{project_id}/terms")
    async def list_terms(
        project_id: UUID, who: PrincipalDep, before: Before = None, limit: Limit = 50
    ) -> list[TermOut]:
        return [TermOut.of(t) for t in await projects.terms(who.org_id, project_id, before, limit)]

    @router.put("/projects/{project_id}/terms")
    async def save_term(project_id: UUID, body: TermIn, who: PrincipalDep) -> Imported:
        """Adds a term, or replaces the one with the same source."""
        return Imported(imported=await projects.save_terms(who.org_id, project_id, [body.term()], who.actor))

    @router.post("/projects/{project_id}/glossary")
    async def import_glossary(project_id: UUID, body: GlossaryIn, who: PrincipalDep) -> Imported:
        """CSV with the columns source, target, forbidden (separated by ;) and note."""
        return Imported(imported=await projects.import_glossary(who.org_id, project_id, body.text, who.actor))

    @router.delete("/projects/{project_id}/terms/{term_id}", status_code=204)
    async def delete_term(project_id: UUID, term_id: UUID, who: PrincipalDep) -> None:
        await projects.delete_term(who.org_id, project_id, term_id)

    @router.get("/projects/{project_id}/figures")
    async def get_figures(project_id: UUID, who: PrincipalDep) -> FiguresOut:
        return FiguresOut.model_validate(await projects.figures(who.org_id, project_id))

    @router.post("/projects/{project_id}/figures", status_code=202)
    async def start_figures(project_id: UUID, who: PrincipalDep) -> FiguresOut:
        """Works out the quality figures again. Read them until `status` is no longer `working`."""
        return FiguresOut.model_validate(await projects.start_figures(who.org_id, project_id))


def _memory_routes(router: APIRouter, memory: Memory) -> None:
    @router.get("/projects/{project_id}/memory")
    async def list_memory(
        project_id: UUID, who: PrincipalDep, before: Before = None, limit: Limit = 50
    ) -> list[EntryOut]:
        return [EntryOut.model_validate(e) for e in await memory.page(who.org_id, project_id, before, limit)]

    @router.get("/projects/{project_id}/memory/search")
    async def search_memory(
        project_id: UUID, who: PrincipalDep, q: Search, min_score: Annotated[int, Query(ge=30, le=100)] = 60,
        meaning: Annotated[bool, Query(description="Leave this out while a person is still typing")] = True,
    ) -> MatchesOut:
        """Similar text at once, and similar meaning as soon as the text has an embedding."""
        return MatchesOut.model_validate(await memory.search(who.org_id, project_id, q, min_score, meaning))

    @router.delete("/projects/{project_id}/memory/{entry_id}", status_code=204)
    async def delete_entry(project_id: UUID, entry_id: UUID, who: PrincipalDep) -> None:
        await memory.delete(who.org_id, project_id, entry_id)

    @router.post("/projects/{project_id}/tmx", status_code=202)
    async def import_tmx(project_id: UUID, body: TmxIn, who: PrincipalDep) -> ProjectOut:
        """Runs in the background. Read the project until `import_status` is no longer `working`."""
        return ProjectOut.model_validate(await memory.start_import(who.org_id, project_id, body.text, who.actor))

    @router.get("/projects/{project_id}/tmx")
    async def export_tmx(project_id: UUID, who: PrincipalDep) -> Response:
        """The whole memory as a TMX 1.4 file for other translation tools."""
        headers = {"Content-Disposition": 'attachment; filename="memory.tmx"'}
        return Response(await memory.export(who.org_id, project_id), media_type="application/xml", headers=headers)


def _document_routes(router: APIRouter, documents: Documents, drafting: Drafting) -> None:
    @router.get("/projects/{project_id}/documents")
    async def list_documents(
        project_id: UUID, who: PrincipalDep, before: Before = None, limit: Limit = 50
    ) -> list[DocumentOut]:
        return [DocumentOut.model_validate(d) for d in await documents.page(who.org_id, project_id, before, limit)]

    @router.post("/projects/{project_id}/documents", status_code=201)
    async def add_document(project_id: UUID, body: DocumentIn, who: PrincipalDep) -> DocumentOut:
        """Plain text. It is split into sentences, and the export keeps its layout."""
        return DocumentOut.model_validate(
            await documents.add(who.org_id, project_id, body.name, body.text, who.actor)
        )

    @router.get("/documents/{document_id}")
    async def get_document(document_id: UUID, who: PrincipalDep) -> DocumentOut:
        return DocumentOut.model_validate(await documents.get(who.org_id, document_id))

    @router.delete("/documents/{document_id}", status_code=204)
    async def delete_document(document_id: UUID, who: PrincipalDep) -> None:
        """Approved translations stay in the memory."""
        await documents.delete(who.org_id, document_id)

    @router.post("/documents/{document_id}/fill", status_code=202)
    async def fill(document_id: UUID, body: FillIn, who: PrincipalDep) -> DocumentOut:
        """Puts the best match of the memory into each empty segment. People still submit and approve them."""
        return DocumentOut.model_validate(
            await documents.start_fill(who.org_id, document_id, body.min_score, who.actor)
        )

    @router.post("/documents/{document_id}/draft", status_code=202)
    async def draft(document_id: UUID, body: DraftIn, who: PrincipalDep) -> DocumentOut:
        """The AI drafts empty segments. Drafts that fail a check are listed in `task_result`, not stored."""
        return DocumentOut.model_validate(await drafting.start(who.org_id, document_id, body.limit, who.actor))

    @router.get("/documents/{document_id}/export")
    async def export(document_id: UUID, who: PrincipalDep, allow_incomplete: bool = False) -> ExportOut:
        """The translated text in the original layout. Refused while segments are not approved, unless you allow it:
        segments without a translation then keep the source text."""
        return ExportOut.model_validate(await documents.export(who.org_id, document_id, allow_incomplete))


def _segment_routes(router: APIRouter, segments: Segments, memory: Memory) -> None:
    @router.get("/documents/{document_id}/segments")
    async def list_segments(
        document_id: UUID, who: PrincipalDep, status: Status | None = None, after: After = 0, limit: Limit = 50
    ) -> list[SegmentOut]:
        return [SegmentOut.of(s) for s in await segments.page(who.org_id, document_id, status, after, limit)]

    @router.get("/segments/{segment_id}/suggestions")
    async def suggest(segment_id: UUID, who: PrincipalDep) -> MatchesOut:
        """Earlier translations of similar sentences."""
        return MatchesOut.model_validate(await memory.suggest(who.org_id, segment_id))

    @router.get("/segments/{segment_id}/history")
    async def history(segment_id: UUID, who: PrincipalDep) -> list[HistoryOut]:
        """The last 100 changes, the newest first."""
        return [HistoryOut.model_validate(h) for h in await segments.history(who.org_id, segment_id)]

    @router.put("/segments/{segment_id}")
    async def edit(segment_id: UUID, body: Edit, who: PrincipalDep) -> SegmentOut:
        """Saves a translation as a draft, also when it was approved before."""
        return SegmentOut.of(await segments.save(who.org_id, segment_id, body.version, body.target, who.actor))

    @router.post("/segments/{segment_id}/submit")
    async def submit(segment_id: UUID, body: Decision, who: PrincipalDep) -> SegmentOut:
        """Asks for a review. Only a person can: text that a program wrote then counts as theirs."""
        who.require_person()
        return SegmentOut.of(await segments.submit(who.org_id, segment_id, body.version, body.override, who.actor))

    @router.post("/segments/{segment_id}/approve")
    async def approve(segment_id: UUID, body: Decision, who: PrincipalDep) -> SegmentOut:
        """Stores the translation in the memory. The reviewer must be a person who did not edit it last."""
        who.require_person()
        return SegmentOut.of(await segments.approve(who.org_id, segment_id, body.version, body.override, who.actor))

    @router.post("/segments/{segment_id}/request-changes")
    async def request_changes(segment_id: UUID, body: ChangeRequest, who: PrincipalDep) -> SegmentOut:
        """Sends a segment back with a comment. The same people can do this as can approve it."""
        who.require_person()
        return SegmentOut.of(
            await segments.request_changes(who.org_id, segment_id, body.version, body.comment, who.actor)
        )
