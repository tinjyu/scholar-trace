"""Data contracts shared by the extraction, storage and presentation modules.

These Pydantic models describe data in transit: what an Agent returns, the
draft batch kept in memory, and what the user confirms or edits. Persisted
rows are defined by Django models in ``apps.storage.models``. This module
intentionally does not import Django so that the Agent adapter can use it
without configuring a project.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal, Optional, Union

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

# Keep in sync with apps.storage.models; tests assert the values match.
WORK_TYPES = (
    "literature_review",
    "idea_development",
    "data_analysis",
    "code_assistance",
    "text_drafting",
    "text_polishing",
    "translation",
    "other",
    "unclassified",
)
MAPPING_STATUSES = ("matched", "unmatched", "needs_context")
ADOPTION_EXTENTS = ("full", "partial")
PROJECT_TYPES = ("coursework", "paper", "thesis", "other")

WorkType = Literal[
    "literature_review",
    "idea_development",
    "data_analysis",
    "code_assistance",
    "text_drafting",
    "text_polishing",
    "translation",
    "other",
    "unclassified",
]
MappingStatus = Literal["matched", "unmatched", "needs_context"]
AdoptionExtent = Literal["full", "partial"]
ProjectType = Literal["coursework", "paper", "thesis", "other"]

WORK_TYPE_LABELS = {
    "literature_review": "文獻工作",
    "idea_development": "構思討論",
    "data_analysis": "數據整理分析",
    "code_assistance": "程式碼輔助",
    "text_drafting": "文字初稿",
    "text_polishing": "潤色",
    "translation": "翻譯",
    "other": "其他",
    "unclassified": "待分類",
}
MAPPING_STATUS_LABELS = {
    "matched": "已匹配條款",
    "unmatched": "未匹配條款",
    "needs_context": "需要背景或人工判斷",
}
ADOPTION_EXTENT_LABELS = {"full": "全部採用", "partial": "部分採用"}
REVIEW_STATUS_LABELS = {
    "not_configured": "尚未設定核查項",
    "pending": "未開始",
    "in_progress": "檢查中",
    "completed": "已完成目前清單",
}
REVIEW_STATUSES = tuple(REVIEW_STATUS_LABELS)


def _strip(value: str) -> str:
    return value.strip()


def _nonblank(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


def _dedupe_rule_ids(values: list[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        value = value.strip()
        if not value:
            raise ValueError("rule ids must not be blank")
        if value not in seen:
            seen.append(value)
    return seen


Text = Annotated[str, AfterValidator(_strip)]
NonBlank = Annotated[str, AfterValidator(_nonblank)]
RuleIds = Annotated[list[str], AfterValidator(_dedupe_rule_ids)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


def check_mapping(status: str, rule_ids: list[str], reason: str) -> None:
    """Cross-field rules shared by analysis, confirmation and edits."""
    if status == "matched":
        if not rule_ids:
            raise ValueError("matched activities must cite at least one rule id")
        if not reason.strip():
            raise ValueError("matched activities must explain the reason")
    elif status == "unmatched" and rule_ids:
        raise ValueError("unmatched activities must not cite rule ids")


# --- Agent output -----------------------------------------------------------


class ReviewItemDraft(Contract):
    text: NonBlank


class ActivityAnalysis(Contract):
    """One unit of AI work identified by the Agent."""

    model_config = ConfigDict(extra="ignore")

    work_summary: NonBlank
    work_type: WorkType
    mapping_status: MappingStatus
    matched_rule_ids: RuleIds = Field(default_factory=list)
    reason: Text = ""
    suggested_scope: Text = ""
    review_items: list[ReviewItemDraft] = Field(default_factory=list)
    questions: list[NonBlank] = Field(
        default_factory=list,
        description="Questions for the user when mapping_status is needs_context.",
    )

    @field_validator("review_items", mode="before")
    @classmethod
    def _wrap_plain_strings(cls, value):
        # Agents sometimes return review items as plain strings.
        if isinstance(value, list):
            return [{"text": v} if isinstance(v, str) else v for v in value]
        return value

    @model_validator(mode="after")
    def _mapping(self):
        check_mapping(self.mapping_status, self.matched_rule_ids, self.reason)
        return self


class AnalysisResult(Contract):
    """The JSON object an Agent returns after analysing one request."""

    model_config = ConfigDict(extra="ignore")

    activities: list[ActivityAnalysis] = Field(min_length=1)


# --- Draft batch kept in memory --------------------------------------------


class RuleRef(Contract):
    """A rule as cited by a draft activity, copied from the local catalogue."""

    rule_id: str
    rule_version: str
    title: str
    usage_level: str = ""
    text: str
    source_ref: str
    source_url: str = ""


class Activity(ActivityAnalysis):
    """A candidate activity with a locally generated id."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    rules: list[RuleRef] = Field(default_factory=list)


class DraftBatch(Contract):
    operation_id: uuid.UUID
    project_id: uuid.UUID
    rule_set_id: str
    rule_version: str
    activities: list[Activity] = Field(min_length=1)
    agent_name: str = ""
    model_name: str = ""
    request_text: str = ""
    occurred_at: datetime
    created_at: datetime
    status: Literal["pending", "confirmed"] = "pending"
    confirmed_record_ids: list[uuid.UUID] = Field(default_factory=list)

    def activity(self, activity_id: uuid.UUID) -> Activity:
        for activity in self.activities:
            if activity.id == activity_id:
                return activity
        raise KeyError(activity_id)


class DraftSubmission(Contract):
    """Body of POST /drafts sent by the Agent adapter."""

    project_id: uuid.UUID
    # Validated by apps.extraction.validator, which also accepts raw model text.
    analysis: Union[dict, list, str]
    agent_name: Annotated[str, Field(max_length=120), AfterValidator(_strip)] = ""
    model_name: Annotated[str, Field(max_length=200), AfterValidator(_strip)] = ""
    request_text: Text = ""
    occurred_at: Optional[datetime] = None


# --- User confirmation ------------------------------------------------------


class ConfirmedActivity(Contract):
    """The user's decision for one adopted candidate.

    ``None`` keeps the value from the draft; any other value is a correction.
    Partial adoption must state the adopted scope explicitly.
    """

    activity_id: uuid.UUID
    adoption_extent: AdoptionExtent = "full"
    adopted_scope: Optional[Text] = None
    work_summary: Optional[NonBlank] = None
    work_type: Optional[WorkType] = None
    mapping_status: Optional[MappingStatus] = None
    matched_rule_ids: Optional[RuleIds] = None
    reason: Optional[Text] = None
    review_items: Optional[list[NonBlank]] = None
    note: Text = ""

    @model_validator(mode="after")
    def _partial_scope(self):
        if self.adoption_extent == "partial" and not self.adopted_scope:
            raise ValueError("partial adoption requires adopted_scope")
        return self


class Confirmation(Contract):
    """Body of POST /records/confirm. Only listed activities are saved."""

    operation_id: uuid.UUID
    project_id: uuid.UUID
    activities: list[ConfirmedActivity] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique(self):
        ids = [item.activity_id for item in self.activities]
        if len(ids) != len(set(ids)):
            raise ValueError("each activity may be confirmed only once")
        return self


class ManualRecordInput(Contract):
    """Body of POST /records/manual. Ids are generated by the client once
    and reused on retry."""

    record_id: uuid.UUID
    operation_id: uuid.UUID
    project_id: uuid.UUID
    work_summary: NonBlank
    work_type: WorkType = "unclassified"
    mapping_status: MappingStatus = "needs_context"
    matched_rule_ids: RuleIds = Field(default_factory=list)
    reason: Text = ""
    adopted_scope: NonBlank
    adoption_extent: AdoptionExtent = "full"
    agent_name: Annotated[str, Field(max_length=120), AfterValidator(_strip)] = ""
    model_name: Annotated[str, Field(max_length=200), AfterValidator(_strip)] = ""
    occurred_at: Optional[datetime] = None
    note: Text = ""
    review_items: list[NonBlank] = Field(default_factory=list)

    @model_validator(mode="after")
    def _mapping(self):
        check_mapping(self.mapping_status, self.matched_rule_ids, self.reason)
        return self


# --- Edits ------------------------------------------------------------------


class RecordPatch(Contract):
    """Body of PATCH /records/{id}. Omitted fields stay unchanged."""

    expected_version: int = Field(ge=1)
    work_summary: Optional[NonBlank] = None
    work_type: Optional[WorkType] = None
    mapping_status: Optional[MappingStatus] = None
    matched_rule_ids: Optional[RuleIds] = None
    reason: Optional[Text] = None
    adopted_scope: Optional[NonBlank] = None
    adoption_extent: Optional[AdoptionExtent] = None
    agent_name: Optional[Annotated[str, Field(max_length=120), AfterValidator(_strip)]] = None
    model_name: Optional[Annotated[str, Field(max_length=200), AfterValidator(_strip)]] = None
    occurred_at: Optional[datetime] = None
    note: Optional[Text] = None


# Changing any of these invalidates every review item of the record.
RECORD_CONTENT_FIELDS = (
    "work_summary",
    "work_type",
    "mapping_status",
    "matched_rule_ids",
    "reason",
    "adopted_scope",
    "adoption_extent",
)
# Changing these bumps the version but keeps review results.
RECORD_META_FIELDS = ("agent_name", "model_name", "occurred_at", "note")


class ReviewItemCreate(Contract):
    expected_version: int = Field(ge=1)
    text: NonBlank


class ReviewItemPatch(Contract):
    """Text edits and check toggles are submitted separately."""

    expected_version: int = Field(ge=1)
    text: Optional[NonBlank] = None
    note: Optional[Text] = None
    checked: Optional[bool] = None

    @model_validator(mode="after")
    def _one_kind(self):
        if self.text is not None and self.checked is not None:
            raise ValueError("submit text edits and check toggles separately")
        if self.text is None and self.note is None and self.checked is None:
            raise ValueError("nothing to update")
        return self


class ProjectInput(Contract):
    name: Annotated[str, Field(max_length=200), AfterValidator(_nonblank)]
    project_type: ProjectType = "other"
    description: Text = ""
    requirements: Text = ""
