"""Shared builders for tests. Rules here are test data, not guideline text."""

import uuid
from datetime import datetime, timezone

from apps.contracts import Activity, DraftBatch, RuleRef

RULE_VERSION = "test-v1"


def rule_ref(rule_id, title=None, **overrides):
    data = {
        "rule_id": rule_id,
        "rule_version": RULE_VERSION,
        "title": title or f"測試條款 {rule_id}",
        "usage_level": "",
        "text": f"僅供自動化測試的條款內容（{rule_id}）。",
        "source_ref": "測試資料",
        "source_url": "",
    }
    data.update(overrides)
    return RuleRef(**data)


CATALOG = {ref.rule_id: ref for ref in [
    rule_ref("test.polishing", usage_level="需標註"),
    rule_ref("test.literature"),
    rule_ref("test.drafting", usage_level="禁止"),
    rule_ref("test.code"),
]}


def activity(**overrides):
    data = {
        "id": uuid.uuid4(),
        "work_summary": "潤色已完成的論文第 2 節",
        "work_type": "text_polishing",
        "mapping_status": "matched",
        "matched_rule_ids": ["test.polishing"],
        "reason": "已有初稿，只修改語法和表達。",
        "suggested_scope": "論文第 2 節",
        "review_items": [{"text": "逐項審閱修改，確認沒有改變原意。"},
                         {"text": "確認專業術語與其他部分一致。"}],
    }
    data.update(overrides)
    data["rules"] = [CATALOG[r] for r in data["matched_rule_ids"] if r in CATALOG]
    return Activity(**data)


def draft(project_id, activities=None, **overrides):
    now = datetime.now(timezone.utc)
    data = {
        "operation_id": uuid.uuid4(),
        "project_id": project_id,
        "rule_set_id": "test",
        "rule_version": RULE_VERSION,
        "activities": activities or [
            activity(work_summary="整理所提供文獻的對比", work_type="literature_review",
                     matched_rule_ids=["test.literature"], suggested_scope="文獻綜述表",
                     review_items=[{"text": "核對每篇文獻的引用資訊。"}]),
            activity(),
        ],
        "agent_name": "test-agent",
        "model_name": "test-model",
        "occurred_at": now,
        "created_at": now,
    }
    data.update(overrides)
    return DraftBatch(**data)
