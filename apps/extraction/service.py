"""Build DraftBatch objects and keep them in process memory until confirmed.

Drafts live only in this Django process (PLAN.md: 候選記錄先保留在本次本地服務
工作階段的記憶體中). Restarting the server discards unconfirmed drafts.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime
from typing import Optional

from django.utils import timezone

from apps.contracts import Activity, AnalysisResult, DraftBatch

from .rules import RuleCatalog
from .validator import validate_analysis


class DraftStore:
    def __init__(self, limit: int = 500):
        self._lock = threading.Lock()
        self._drafts: dict[uuid.UUID, DraftBatch] = {}
        self._limit = limit

    def put(self, draft: DraftBatch) -> DraftBatch:
        with self._lock:
            self._drafts[draft.operation_id] = draft
            while len(self._drafts) > self._limit:
                self._drafts.pop(next(iter(self._drafts)))
        return draft

    def get(self, operation_id) -> Optional[DraftBatch]:
        try:
            key = uuid.UUID(str(operation_id))
        except ValueError:
            return None
        with self._lock:
            return self._drafts.get(key)

    def for_project(self, project_id, status: Optional[str] = None) -> list[DraftBatch]:
        with self._lock:
            drafts = [d for d in self._drafts.values() if str(d.project_id) == str(project_id)]
        if status:
            drafts = [d for d in drafts if d.status == status]
        return sorted(drafts, key=lambda d: d.created_at, reverse=True)

    def mark_confirmed(self, operation_id, record_ids) -> None:
        with self._lock:
            draft = self._drafts.get(operation_id)
            if draft is not None:
                ids = list(dict.fromkeys([*draft.confirmed_record_ids, *record_ids]))
                self._drafts[operation_id] = draft.model_copy(
                    update={"status": "confirmed", "confirmed_record_ids": ids}
                )

    def clear(self) -> None:
        with self._lock:
            self._drafts.clear()


store = DraftStore()


def build_draft(
    project,
    analysis: AnalysisResult,
    catalog: RuleCatalog,
    *,
    agent_name: str = "",
    model_name: str = "",
    request_text: str = "",
    occurred_at: Optional[datetime] = None,
) -> DraftBatch:
    """Attach local ids and rule snapshots. The Agent never chooses ids."""
    now = timezone.now()
    activities = []
    for item in analysis.activities:
        refs = [catalog.get(rule_id).ref() for rule_id in item.matched_rule_ids]
        activities.append(Activity(id=uuid.uuid4(), rules=refs, **item.model_dump()))
    return DraftBatch(
        operation_id=uuid.uuid4(),
        project_id=project.id,
        rule_set_id=catalog.rule_set_id,
        rule_version=catalog.version,
        activities=activities,
        agent_name=agent_name,
        model_name=model_name,
        request_text=request_text,
        occurred_at=occurred_at or now,
        created_at=now,
    )


def submit_analysis(project, raw, catalog: RuleCatalog, **meta) -> DraftBatch:
    """Validate Agent output and store a new draft. Raises AnalysisError."""
    analysis = validate_analysis(raw, catalog, project.project_type)
    return store.put(build_draft(project, analysis, catalog, **meta))


def draft_summary(draft: DraftBatch) -> str:
    """Short text the Agent appends to its reply."""
    from apps.contracts import MAPPING_STATUS_LABELS, WORK_TYPE_LABELS

    lines = [f"ScholarTrace 已分析 {len(draft.activities)} 項 AI 工作（尚未入庫，需您確認）："]
    for number, activity in enumerate(draft.activities, start=1):
        rules = "、".join(f"{r.title}（{r.source_ref}）" for r in activity.rules) or "無"
        lines.append(
            f"{number}. [{WORK_TYPE_LABELS[activity.work_type]}] {activity.work_summary}"
            f" — {MAPPING_STATUS_LABELS[activity.mapping_status]}；條款：{rules}"
        )
        for question in activity.questions:
            lines.append(f"   待確認：{question}")
    return "\n".join(lines)
