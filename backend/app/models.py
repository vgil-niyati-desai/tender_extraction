from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


PageState = Literal["readable", "partially_readable", "unreadable", "pending"]
RequirementCategory = Literal[
    "eligibility",
    "technical",
    "experience",
    "financial",
    "personnel",
    "certification",
    "document",
    "submission",
    "other",
]
QualificationCategory = Literal[
    "eligibility",
    "technical",
    "experience",
    "financial",
    "personnel",
    "certification",
    "document",
    "other",
]
ReportType = Literal["requirements", "qualification"]
MandatoryStatus = Literal["mandatory", "conditional", "optional", "unclear"]
RelationshipKind = Literal["parent_of", "child_of", "repeats", "conflicts_with", "related"]


class TenderMetadata(StrictModel):
    title: str | None = None
    issuing_authority: str | None = None
    reference_number: str | None = None
    issue_date: str | None = None
    submission_deadline: str | None = None
    source_page: int | None = Field(default=None, ge=1)


class TableContent(StrictModel):
    title: str | None = None
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    source_text: str


class ClauseContent(StrictModel):
    clause_reference: str | None = None
    heading: str | None = None
    text: str
    continues_from_previous_page: bool = False
    continues_to_next_page: bool = False


class PageReading(StrictModel):
    page_number: int = Field(ge=1)
    printed_page_label: str | None = None
    state: PageState
    transcription: str
    tables: list[TableContent] = Field(default_factory=list)
    forms_and_annexures: list[str] = Field(default_factory=list)
    clauses: list[ClauseContent] = Field(default_factory=list)
    unreadable_regions: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SourceSpan(StrictModel):
    page_number: int = Field(ge=1)
    clause_reference: str | None = None
    quote: str = Field(min_length=1)
    source_kind: Literal["text", "table", "form", "image"]
    locator: str | None = None


class Requirement(StrictModel):
    local_id: str = Field(min_length=1)
    category: RequirementCategory
    title: str
    obligation: str
    mandatory_status: MandatoryStatus
    condition_or_exception: str | None = None
    threshold: str | None = None
    threshold_unit: str | None = None
    deadline: str | None = None
    evidence_requested: list[str] = Field(default_factory=list)
    source_spans: list[SourceSpan] = Field(min_length=1)
    ambiguity_warnings: list[str] = Field(default_factory=list)


class QualificationCriterion(StrictModel):
    local_id: str = Field(min_length=1)
    category: QualificationCategory
    criterion: str
    mandatory_status: MandatoryStatus
    threshold: str | None = None
    threshold_unit: str | None = None
    conditions_or_exceptions: list[str] = Field(default_factory=list)
    evidence_requested: list[str] = Field(default_factory=list)
    source_spans: list[SourceSpan] = Field(min_length=1)
    ambiguity_warnings: list[str] = Field(default_factory=list)


class ChunkAnalysis(StrictModel):
    pages_covered: list[int] = Field(min_length=1)
    requirements: list[Requirement] = Field(default_factory=list)
    qualification_criteria: list[QualificationCriterion] = Field(default_factory=list)
    informational_content_excluded: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)


class PrimaryChunkAnalysis(ChunkAnalysis):
    # An explicit explanation is required before an empty segment can count.
    no_findings_reason: str | None = None
    no_findings_evidence: SourceSpan | None = None


class PrimaryAnalysisProgress(StrictModel):
    processed_segments: int = 0
    segments_with_findings: int = 0
    confirmed_empty_segments: int = 0
    truncated_segments: int = 0
    rejected_segments: int = 0
    fully_analyzed_pages: int = 0
    segments: list[dict] = Field(default_factory=list)


class ReportSection(StrictModel):
    section_id: str = Field(min_length=1)
    heading: str = Field(min_length=1)
    narrative: str = Field(min_length=1)
    pages_covered: list[int] = Field(min_length=1)
    finding_ids: list[str] = Field(default_factory=list)


class PreparedReportChunk(StrictModel):
    report_type: ReportType
    chunk_id: str = Field(min_length=1)
    pages_covered: list[int] = Field(min_length=1)
    executive_summary: str = Field(min_length=1)
    sections: list[ReportSection] = Field(min_length=1)
    record_ids_accounted_for: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)


class Relationship(StrictModel):
    source_id: str
    target_id: str
    kind: RelationshipKind
    explanation: str
    source_spans: list[SourceSpan] = Field(min_length=1)


class RelationshipDecision(StrictModel):
    source_id: str
    target_id: str
    verdict: Literal["related", "unrelated", "unresolved"]
    explanation: str


class Synthesis(StrictModel):
    requirement_ids_accounted_for: list[str] = Field(default_factory=list)
    qualification_ids_accounted_for: list[str] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)
    decisions: list[RelationshipDecision] = Field(default_factory=list)
    tender_metadata: TenderMetadata
    ambiguities: list[str] = Field(default_factory=list)


class AuditFinding(StrictModel):
    issue_type: Literal[
        "possible_omission",
        "missed_requirement",
        "unsupported_classification",
        "unsupported_threshold",
        "unsupported_reference",
        "incorrect_interpretation",
        "possible_duplicate",
        "conflict",
        "ambiguous",
        "other",
    ]
    description: str
    related_ids: list[str] = Field(default_factory=list)
    source_spans: list[SourceSpan] = Field(default_factory=list)


class RecordReview(StrictModel):
    primary_record_id: str = Field(min_length=1)
    verdict: Literal["supported", "partially_supported", "unsupported", "ambiguous"]
    explanation: str
    source_spans: list[SourceSpan] = Field(min_length=1)


class ReportContentReview(StrictModel):
    report_type: ReportType
    chunk_id: str = Field(min_length=1)
    page_number: int = Field(ge=1)
    reviewed_section_ids: list[str] = Field(default_factory=list)
    verdict: Literal["supported", "corrected", "unsupported", "ambiguous"]
    explanation: str
    source_spans: list[SourceSpan] = Field(default_factory=list)
    corrected_executive_summary: str | None = None
    corrected_sections: list[ReportSection] = Field(default_factory=list)


class RequirementCorrection(StrictModel):
    record_id: str = Field(min_length=1)
    rationale: str
    corrected_record: Requirement


class QualificationCorrection(StrictModel):
    record_id: str = Field(min_length=1)
    rationale: str
    corrected_record: QualificationCriterion


class IndependentAudit(StrictModel):
    pages_reviewed: list[int] = Field(min_length=1)
    incomplete_units: list[str] = Field(default_factory=list)
    independently_found_requirements: list[Requirement] = Field(default_factory=list)
    independently_found_qualification_criteria: list[QualificationCriterion] = Field(
        default_factory=list
    )
    reviewed_primary_records: list[RecordReview] = Field(default_factory=list)
    reviewed_report_content: list[ReportContentReview] = Field(default_factory=list)
    requirement_corrections: list[RequirementCorrection] = Field(default_factory=list)
    qualification_corrections: list[QualificationCorrection] = Field(default_factory=list)
    findings: list[AuditFinding] = Field(default_factory=list)
    unreadable_regions: list[SourceSpan] = Field(default_factory=list)


class FindingReviewBatch(StrictModel):
    pages_reviewed: list[int] = Field(min_length=1)
    reviewed_primary_records: list[RecordReview] = Field(default_factory=list)
    requirement_corrections: list[RequirementCorrection] = Field(default_factory=list)
    qualification_corrections: list[QualificationCorrection] = Field(default_factory=list)
    findings: list[AuditFinding] = Field(default_factory=list)
    unreadable_regions: list[SourceSpan] = Field(default_factory=list)


class FindingVerdictBatch(StrictModel):
    pages_reviewed: list[int] = Field(min_length=1)
    reviewed_primary_records: list[RecordReview] = Field(default_factory=list)
    requirement_corrections: list[RequirementCorrection] = Field(default_factory=list)
    qualification_corrections: list[QualificationCorrection] = Field(default_factory=list)


class CorrectionReviewBatch(StrictModel):
    pages_reviewed: list[int] = Field(min_length=1)
    reviewed_primary_records: list[RecordReview] = Field(default_factory=list)


class ReportReviewBatch(StrictModel):
    pages_reviewed: list[int] = Field(min_length=1)
    reviewed_report_content: list[ReportContentReview] = Field(default_factory=list)


class PageStatus(StrictModel):
    page_number: int = Field(ge=1)
    state: PageState
    primary_read_state: PageState = "pending"
    reviewer_read_state: PageState = "pending"
    analyzed: bool = False
    independently_reviewed: bool = False
    primary_analyzed: bool = False
    reviewer_analyzed: bool = False
    reviewer_reviewed: bool = False
    issue_count: int = 0
    issue_messages: list[str] = Field(default_factory=list)


class ModelRunStatus(StrictModel):
    role: Literal["primary_reader", "independent_reviewer"]
    model_id: str
    state: Literal["pending", "running", "complete", "incomplete", "failed"] = "pending"
    stage: str = "queued"
    pages_completed: int = 0
    error_code: str | None = None


class JobStatus(StrictModel):
    job_id: str
    status: Literal["queued", "processing", "complete", "incomplete", "failed"]
    stage: str
    original_filename: str
    created_at: str
    updated_at: str
    page_count: int
    pages: list[PageStatus] = Field(default_factory=list)
    model_runs: list[ModelRunStatus] = Field(default_factory=list)
    requirements_report_prepared: bool = False
    qualification_report_prepared: bool = False
    requirements_report_reviewed: bool = False
    qualification_report_reviewed: bool = False
    analysis_completed: bool = False
    independent_review_completed: bool = False
    relationship_analysis_completed: bool = False
    reconciliation_completed: bool = False
    report_preparation_completed: bool = False
    pdf_rendering_completed: bool = False
    publication_completed: bool = False
    unresolved_disagreements: int = 0
    primary_analysis_chunks_completed: int = 0
    primary_analysis_progress: PrimaryAnalysisProgress = Field(default_factory=PrimaryAnalysisProgress)
    issues: list[str] = Field(default_factory=list)
    reports_available: bool = False
    partial_reports: list[ReportType] = Field(default_factory=list)
    error_code: str | None = None
