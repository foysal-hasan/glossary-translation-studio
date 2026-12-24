"""Request and response shapes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from foundation.api.text import Text, no_null_bytes
from products.glossary_translation_studio.application.meaning import Meaning
from products.glossary_translation_studio.application.ports import SavedTerm
from products.glossary_translation_studio.application.segments import SegmentView
from products.glossary_translation_studio.domain.projects import MAX_TARGET, Origin, Status, Task, Work
from products.glossary_translation_studio.domain.quality import MAX_FORBIDDEN, MAX_NOTE, MAX_TERM, Term

NoNull = AfterValidator(no_null_bytes)
Lang = Annotated[str, Field(pattern=r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3}$", description="Such as en or pt-BR")]
Name = Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True), NoNull]
TermText = Annotated[str, StringConstraints(min_length=1, max_length=MAX_TERM, strip_whitespace=True), NoNull]
Note = Annotated[str, StringConstraints(max_length=1000, strip_whitespace=True), NoNull]


class FromAttributes(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ProjectIn(BaseModel):
    name: Name
    source_lang: Lang
    target_lang: Lang


class ImportResult(BaseModel):
    imported: int = 0
    skipped: int = Field(default=0, description="Entries that were too long")


class ProjectOut(FromAttributes):
    id: UUID
    name: str
    source_lang: str
    target_lang: str
    import_status: Work = Field(description="The last TMX import")
    import_result: ImportResult
    import_error: str | None
    created_by: str
    created_at: datetime


class TermIn(BaseModel):
    source: TermText
    target: TermText
    forbidden: list[TermText] = Field(default=[], max_length=MAX_FORBIDDEN)
    note: Text = Field(default="", max_length=MAX_NOTE)

    def term(self) -> Term:
        return Term(self.source, self.target, tuple(self.forbidden), self.note)


class TermOut(BaseModel):
    id: UUID
    source: str
    target: str
    forbidden: list[str]
    note: str

    @classmethod
    def of(cls, saved: SavedTerm) -> TermOut:
        return cls(id=saved.id, **vars(saved.term))


class GlossaryIn(BaseModel):
    text: Text = Field(min_length=1, max_length=1_000_000, description="CSV: source, target, forbidden, note")


class TmxIn(BaseModel):
    text: Text = Field(min_length=1, max_length=5_000_000)


class Imported(BaseModel):
    imported: int


class EntryOut(FromAttributes):
    id: UUID
    source: str
    target: str
    origin: str
    created_by: str
    updated_at: datetime


class TextMatchOut(FromAttributes):
    id: UUID
    score: int = Field(description="0 to 100. Only identical text has 100")
    source: str
    target: str
    adapted: bool = Field(description="The numbers in the target were changed to those of the new source")


class MeaningMatchOut(FromAttributes):
    id: UUID
    source: str
    target: str
    similarity: float


class MatchesOut(FromAttributes):
    matches: list[TextMatchOut]
    similar: list[MeaningMatchOut] = Field(description="Entries that only the search by meaning found")
    meaning: Meaning = Field(description="If `pending`, ask again in a moment to get `similar` too")


class DocumentIn(BaseModel):
    name: Name
    text: Text = Field(min_length=1, max_length=1_000_000)


class DocumentOut(FromAttributes):
    id: UUID
    project_id: UUID
    name: str
    segments: int
    approved: int
    waiting: int = Field(description="Segments without a translation")
    task: Task | None = Field(description="What was done last for the whole document")
    task_status: Work
    task_result: dict[str, Any] = Field(description="`filled`, or `drafted` and `rejected` with reasons")
    task_error: str | None
    created_by: str
    created_at: datetime


class FillIn(BaseModel):
    min_score: int = Field(default=75, ge=50, le=100)


class DraftIn(BaseModel):
    limit: int = Field(default=100, ge=1, le=500, description="Segments to draft at most")


class IssueOut(FromAttributes):
    severity: str = Field(description="An `error` blocks submitting and approving")
    rule: str
    message: str


class TermHint(FromAttributes):
    source: str
    target: str
    note: str


class SegmentOut(BaseModel):
    id: UUID
    document_id: UUID
    position: int
    source: str
    target: str
    status: Status
    origin: Origin
    score: int | None
    translator: str
    reviewer: str
    comment: str
    version: int = Field(description="Send this back with a change")
    issues: list[IssueOut]
    terms: list[TermHint]

    @classmethod
    def of(cls, view: SegmentView) -> SegmentOut:
        issues = [IssueOut.model_validate(i) for i in view.issues]
        terms = [TermHint.model_validate(t) for t in view.terms]
        return cls(**{**vars(view.segment), "issues": issues, "terms": terms})


Version = Annotated[int, Field(ge=1, le=2**31 - 1, description="The version you saw. A newer one gives a conflict")]


class Edit(BaseModel):
    target: Text = Field(max_length=MAX_TARGET)
    version: Version


class Decision(BaseModel):
    version: Version
    override: Note = Field(default="", description="Why a text that fails a check is accepted")


class ChangeRequest(BaseModel):
    version: Version
    comment: Note


class HistoryOut(FromAttributes):
    created_at: datetime
    actor: str
    action: str
    target: str
    comment: str


class ExportOut(FromAttributes):
    name: str
    text: str
    not_approved: list[int] = Field(description="Positions of segments that are not approved")


class WeakTerm(BaseModel):
    term: str
    correct: int
    expected: int


class Inconsistent(BaseModel):
    source: str
    targets: list[str]


class FiguresResult(BaseModel):
    segments: int
    translated: int
    status: dict[Status, int]
    approved_percent: float | None
    term_accuracy_percent: float | None
    weak_terms: list[WeakTerm]
    words_by_origin: dict[str, int]
    memory_reuse_percent: float | None
    issues: dict[str, int]
    suggestion_kept_percent: dict[str, float]
    inconsistent: list[Inconsistent] = Field(description="The first 100")
    inconsistent_total: int


class FiguresOut(FromAttributes):
    status: Work
    result: FiguresResult | None
    error: str | None
    updated_at: datetime | None
