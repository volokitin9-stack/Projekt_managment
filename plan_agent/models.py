"""Core data structures shared by every stage of the pipeline.

The parsers produce :class:`RawTable` objects (format-independent grids),
schema detection produces :class:`TableSchema`, extraction produces
:class:`ProjectRecord` objects, and the sync engine produces :class:`ChangePlan`
entries.  Nothing in here talks to the network or the filesystem.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional


# --------------------------------------------------------------------------- #
# Parsing layer
# --------------------------------------------------------------------------- #
@dataclass
class Cell:
    value: Any
    merged: bool = False          # value was propagated from a merged range
    merge_origin: Optional[tuple[int, int]] = None
    bold: bool = False
    fill: Optional[str] = None    # background colour (useful for group rows)
    comment: Optional[str] = None  # spreadsheet cell note

    def text(self) -> str:
        if self.value is None:
            return ""
        return str(self.value).strip()

    def is_empty(self) -> bool:
        return self.text() == ""


@dataclass
class RawTable:
    """A rectangular grid of cells extracted from one worksheet/section."""
    source: str                    # sheet name, "page 2 table 1", ...
    rows: list[list[Cell]]
    row_numbers: list[int]         # original 1-based row numbers in the source
    outline_levels: list[int] = field(default_factory=list)  # Excel row grouping
    hidden_rows: set[int] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)

    @property
    def width(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def cell(self, r: int, c: int) -> Cell:
        row = self.rows[r]
        return row[c] if c < len(row) else Cell(None)


@dataclass
class ParsedFile:
    path: str
    file_format: str
    tables: list[RawTable]
    sheet_names: list[str]
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Schema detection
# --------------------------------------------------------------------------- #
@dataclass
class ColumnMapping:
    index: int
    header: str                    # combined header text ("Scanning / Plan")
    role: Optional[str]            # e.g. "engineer", "stage_date:scanning:planned"
    confidence: float
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class Layout(str, Enum):
    WIDE = "wide"          # one row = one project, stages laid out as columns
    LONG = "long"          # several rows (activities) per project
    UNKNOWN = "unknown"


@dataclass
class TableSchema:
    source: str
    relevant: bool
    header_rows: list[int]          # indexes into RawTable.rows
    data_start: int
    columns: list[ColumnMapping]
    layout: Layout
    group_row_indexes: list[int] = field(default_factory=list)
    group_levels_role: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    score: float = 0.0

    def role_index(self, role: str) -> Optional[int]:
        for c in self.columns:
            if c.role == role:
                return c.index
        return None

    def roles(self) -> set[str]:
        return {c.role for c in self.columns if c.role}


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #
class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    REVIEW = "review"      # record must not be synced automatically
    ERROR = "error"        # record is invalid


@dataclass
class Issue:
    severity: Severity
    code: str
    message: str
    field: Optional[str] = None
    source: Optional[str] = None
    row: Optional[int] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d


@dataclass
class Activity:
    """One engineering activity/stage occurrence for a project."""
    name: str                      # original activity text from the file
    stage: Optional[str]           # mapped dashboard stage or None if unmapped
    stage_mapped: bool
    status: Optional[str] = None   # normalised: done / in_progress / pending / blocked / cancelled
    status_raw: Optional[str] = None
    planned_start: Optional[str] = None
    planned_end: Optional[str] = None
    actual_end: Optional[str] = None
    engineer: Optional[str] = None
    depends_on: list[str] = field(default_factory=list)
    comment: Optional[str] = None
    source_row: Optional[int] = None
    details: dict = field(default_factory=dict)   # profile-specific facts (hours, task group, ...)

    def to_dict(self) -> dict:
        d = {k: v for k, v in asdict(self).items()}
        if not d["details"]:
            d.pop("details")
        return d


# Dashboard fields the agent may write.  Must stay in sync with the backend
# schema; the client additionally verifies against GET /api/agent/schema.
# Field names of the Штурман project API (the dashboard is the system of
# record).  The agent maps its internal vocabulary onto these in to_payload():
#   current_stage (derived from PLANNED work) -> planned_stage  (a suggestion;
#       the confirmed Kanban stage `status` is never written by the agent)
#   project_status -> work_status, planned_end_date -> planned_deadline
#   priority medium -> normal (Штурман scale critical/high/normal/low)
#   stage test_prototype -> prototype
PROJECT_FIELDS = [
    "external_project_id", "record_category", "project_name", "manufacturer", "vehicle_model", "product_type",
    "article_number", "assigned_engineer", "priority", "priority_original", "planned_stage", "work_status",
    "description", "planned_deadline", "planned_start_date", "actual_completion_date", "completion_confirmed",
    "completion_reason", "completion_detected_at", "completion_last_seen_month", "completion_source_version",
    "source_file", "source_sheet", "source_row", "source_rows", "last_plan_month", "extra_attributes",
    "dependencies", "stages",
]
STAGE_TO_DASHBOARD = {"scanning": "scanning", "development": "development", "test_prototype": "prototype",
                      "measurement": "measurement", "documentation": "documentation"}
PRIORITY_TO_DASHBOARD = {"high": "high", "medium": "normal", "low": "low"}
RECORD_CATEGORIES = ["main_project", "additional_work", "backlog"]


@dataclass
class ProjectRecord:
    external_project_id: Optional[str] = None
    project_name: Optional[str] = None
    manufacturer: Optional[str] = None
    vehicle_model: Optional[str] = None
    product_type: Optional[str] = None
    article_number: Optional[str] = None
    assigned_engineer: Optional[str] = None
    priority: Optional[str] = None
    current_stage: Optional[str] = None
    project_status: Optional[str] = None
    # Tri-state, independent of project_status: None = documentation stage not examined this run
    # (e.g. absent from this month's sheet - never touches a prior value); True = a documentation
    # ("Оформление КД") row confirmed "ОК" this run; False = a documentation row WAS present this run
    # but did not carry the mark. Sync-time (sync.py's build_plan) keeps True sticky: once a project
    # is matched with completion_confirmed already true on the dashboard, ANY proposed change -
    # including this field regressing to false - is held for review instead of applied, so a later
    # run never reopens it automatically - see docs/KO_COMPLETION_STATUS.md.
    completion_confirmed: Optional[bool] = None
    # The four fields below are set together, once, at the same moment completion_confirmed first
    # becomes True (see workflow.py:derive / profiles/monthly_plan.py:_derive) - never re-sent as an
    # update afterwards, because the sticky rule above blocks any further change to an already
    # completed project wholesale. completion_detected_at is when the system noticed it, not a
    # (possibly unknown) real completion date - never fabricated; see actual_completion_date for an
    # honest completion date when the source actually states one.
    completion_reason: Optional[str] = None            # "ko_ok" (this module) | "removed_from_next_month" (Node-side, see server/completionRules.js)
    completion_detected_at: Optional[str] = None        # ISO timestamp of detection, not of completion
    completion_last_seen_month: Optional[str] = None    # YYYY-MM the project was last confirmed present
    completion_source_version: Optional[str] = None     # file/version that justified the decision
    planned_start_date: Optional[str] = None
    planned_end_date: Optional[str] = None
    actual_completion_date: Optional[str] = None
    description: Optional[str] = None
    activities: list[Activity] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    extra_attributes: dict[str, Any] = field(default_factory=dict)
    source_file: Optional[str] = None
    source_sheet: Optional[str] = None
    source_row: Optional[int] = None
    source_rows: list[int] = field(default_factory=list)
    raw_values: dict[str, Any] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    record_category: str = "main_project"          # main_project | additional_work | backlog
    last_plan_month: Optional[str] = None          # YYYY-MM of a monthly plan
    # Month-scoped activities for the backend's project_activities table.  When
    # set, the legacy "stages" JSON is not written.
    activity_payload: Optional[list[dict]] = None
    activity_month: Optional[str] = None

    # ------------------------------------------------------------------ #
    def identity_key(self) -> Optional[str]:
        """Key used to group rows into one project inside a file."""
        from .normalize import norm_key  # local import to avoid a cycle
        if self.external_project_id:
            return "ext:" + norm_key(self.external_project_id)
        if self.article_number:
            return "art:" + norm_key(self.article_number)
        parts = [self.manufacturer, self.vehicle_model, self.product_type]
        if all(parts):
            return "cmp:" + "|".join(norm_key(p) for p in parts)
        if self.project_name:
            return "name:" + norm_key(self.project_name)
        return None

    def needs_review(self) -> bool:
        return any(i.severity in (Severity.REVIEW, Severity.ERROR) for i in self.issues)

    def has_errors(self) -> bool:
        return any(i.severity == Severity.ERROR for i in self.issues)

    def add_issue(self, severity: Severity, code: str, message: str, field_name: str | None = None):
        self.issues.append(Issue(severity, code, message, field_name, self.source_sheet, self.source_row))

    def to_payload(self) -> dict:
        """Dashboard payload (only fields the dashboard understands)."""
        payload = {
            "external_project_id": self.external_project_id,
            "project_name": self.project_name,
            "manufacturer": self.manufacturer,
            "vehicle_model": self.vehicle_model,
            "product_type": self.product_type,
            "article_number": self.article_number,
            "assigned_engineer": self.assigned_engineer,
            "priority": PRIORITY_TO_DASHBOARD.get(self.priority) if self.priority else None,
            "priority_original": self.extra_attributes.get("priority_original"),
            # only a suggestion; additional stages (extra:...) are not Kanban columns
            "planned_stage": STAGE_TO_DASHBOARD.get(self.current_stage) if self.current_stage else None,
            "work_status": self.project_status,
            "planned_start_date": self.planned_start_date,
            "planned_deadline": self.planned_end_date,
            "actual_completion_date": self.actual_completion_date,
            # tri-state: None is omitted on write by the backend (never clears a value); see the
            # field's own docstring on ProjectRecord and ownership.py's dedicated merge rule.
            "completion_confirmed": self.completion_confirmed,
            "completion_reason": self.completion_reason,
            "completion_detected_at": self.completion_detected_at,
            "completion_last_seen_month": self.completion_last_seen_month,
            "completion_source_version": self.completion_source_version,
            "description": self.description,
            # activity source rows are left out so that moving rows in the
            # file is not mistaken for a change of the project's stages
            "stages": None if self.activity_payload is not None else
                      ([{k: v for k, v in a.to_dict().items() if k != "source_row"} for a in self.activities] or None),
            "dependencies": self.dependencies or None,
            "extra_attributes": self.extra_attributes or None,
            "source_file": self.source_file,
            "source_sheet": self.source_sheet,
            "source_row": self.source_row,
            "source_rows": self.source_rows or None,
            "record_category": self.record_category,
            "last_plan_month": self.last_plan_month,
        }
        return payload

    def to_dict(self) -> dict:
        d = self.to_payload()
        d["current_stage"] = self.current_stage
        d["project_status"] = self.project_status
        d["issues"] = [i.to_dict() for i in self.issues]
        return d


# --------------------------------------------------------------------------- #
# Synchronisation
# --------------------------------------------------------------------------- #
class ChangeType(str, Enum):
    NEW = "new"
    UPDATE = "update"
    UNCHANGED = "unchanged"
    DUPLICATE = "duplicate_candidate"
    REVIEW = "review"
    ERROR = "error"


@dataclass
class FieldChange:
    field: str
    old: Any
    new: Any


@dataclass
class Conflict:
    field: str
    dashboard_value: Any
    file_value: Any
    resolution: str              # "kept_dashboard" | "overwritten" | "skipped"
    reason: str


@dataclass
class ChangePlan:
    record: ProjectRecord
    change_type: ChangeType
    dashboard_id: Optional[Any] = None
    dashboard_version: Optional[int] = None
    changes: list[FieldChange] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    candidates: list[dict] = field(default_factory=list)   # duplicate candidates
    activity_changes: list[str] = field(default_factory=list)  # "+key", "~key.field", "-key"
    reason: str = ""
    result: Optional[str] = None     # filled after execution: ok / failed / skipped
    error: Optional[str] = None
    held_for_review: bool = False    # automatic mode held (part of) this change for approval
    withheld: list[FieldChange] = field(default_factory=list)   # automatic mode: changes not applied
    workflow: Optional[dict] = None          # stage / priority / next-action decision sent to the backend
    workflow_changed: bool = False           # the decision differs from what the dashboard stored

    def to_dict(self) -> dict:
        return {
            "held_for_review": self.held_for_review,
            "withheld": [asdict(c) for c in self.withheld],
            "workflow": self.workflow,
            "workflow_changed": self.workflow_changed,
            "project": self.record.project_name,
            "identity": self.record.identity_key(),
            "source": f"{self.record.source_sheet}!{self.record.source_row}",
            "category": self.record.record_category,
            "external_project_id": self.record.external_project_id,
            "change_type": self.change_type.value,
            "activity_changes": self.activity_changes,
            "dashboard_id": self.dashboard_id,
            "changes": [asdict(c) for c in self.changes],
            "conflicts": [asdict(c) for c in self.conflicts],
            "candidates": self.candidates,
            "reason": self.reason,
            "result": self.result,
            "error": self.error,
            "issues": [i.to_dict() for i in self.record.issues],
        }
