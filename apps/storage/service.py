"""Confirmation, editing and review services for persisted records.

Every write runs inside one outermost ``transaction.atomic()`` block. Content
edits and review toggles lock the parent record and compare the version the
client saw, following PLAN.md「人工修改與核查狀態」.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Mapping, Optional

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.contracts import (
    ADOPTION_EXTENT_LABELS,
    MAPPING_STATUS_LABELS,
    RECORD_CONTENT_FIELDS,
    REVIEW_STATUS_LABELS,
    REVIEW_STATUSES,
    WORK_TYPE_LABELS,
    Confirmation,
    DraftBatch,
    ManualRecordInput,
    ProjectInput,
    RecordPatch,
    ReviewItemCreate,
    ReviewItemPatch,
    RuleRef,
    check_mapping,
)

from . import repository as repo
from .models import Project, ReviewItem, UsageRecord

RuleCatalog = Mapping[str, RuleRef]


# --- Errors -----------------------------------------------------------------


class ServiceError(Exception):
    status = 400
    code = "invalid"

    def __init__(self, message: str, errors: Optional[list[dict]] = None, **extra):
        super().__init__(message)
        self.message = message
        self.errors = errors or []
        self.extra = extra

    def as_dict(self) -> dict:
        data = {"error": self.code, "message": self.message}
        if self.errors:
            data["errors"] = self.errors
        data.update(self.extra)
        return data


class ValidationFailed(ServiceError):
    code = "validation_failed"


class NotFound(ServiceError):
    status = 404
    code = "not_found"


class VersionConflict(ServiceError):
    status = 409
    code = "version_conflict"


class DuplicateConflict(ServiceError):
    """A retry reused an existing record id with different content."""

    status = 409
    code = "duplicate_conflict"


def field_error(loc, msg: str) -> dict:
    if isinstance(loc, str):
        loc = [loc]
    return {"loc": list(loc), "msg": msg}


# --- Projects ---------------------------------------------------------------


def create_project(data: ProjectInput) -> Project:
    now = timezone.now()
    return Project.objects.create(**data.model_dump(), created_at=now, updated_at=now)


def update_project(project_id, data: ProjectInput) -> Project:
    with transaction.atomic():
        project = Project.objects.select_for_update().filter(pk=project_id).first()
        if project is None:
            raise NotFound("项目不存在")
        for key, value in data.model_dump().items():
            setattr(project, key, value)
        project.updated_at = timezone.now()
        project.save()
        return project


def require_project(project_id) -> Project:
    project = repo.get_project(project_id)
    if project is None:
        raise NotFound("项目不存在")
    return project


# --- Confirmation -----------------------------------------------------------


@dataclass
class _NewRecord:
    id: uuid.UUID
    fields: dict
    rules: list[RuleRef]
    review_texts: list[str]
    # False when occurred_at was defaulted to "now" rather than supplied, so a
    # retry cannot be expected to reproduce it.
    compare_time: bool = True


def _resolve_rules(rule_ids, known: Mapping[str, RuleRef], catalog: RuleCatalog, loc) -> list[RuleRef]:
    refs, errors = [], []
    for index, rule_id in enumerate(rule_ids):
        ref = known.get(rule_id) or catalog.get(rule_id)
        if ref is None:
            errors.append(field_error([*loc, index], f"未知条款 ID：{rule_id}"))
        else:
            refs.append(ref)
    if errors:
        raise ValidationFailed("条款 ID 无效", errors)
    return refs


def _check_mapping(status, rule_ids, reason, loc) -> None:
    try:
        check_mapping(status, rule_ids, reason)
    except ValueError as exc:
        raise ValidationFailed("匹配状态与条款不一致", [field_error(loc, str(exc))]) from exc


_FINGERPRINT_FIELDS = ["work_summary", "work_type", "mapping_status", "reason", "adopted_scope",
                       "adoption_extent", "agent_name", "model_name", "note"]


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    """Interpret naive datetimes the way Django stores them (default zone)."""
    if value is not None and timezone.is_naive(value):
        return timezone.make_aware(value, timezone.get_default_timezone())
    return value


def _fingerprint(project_id, operation_id, source, fields: dict, rule_ids, review_texts,
                 compare_time: bool = True) -> dict:
    data = {
        "project_id": str(project_id),
        "operation_id": str(operation_id),
        "source": source,
        **{key: fields[key] for key in _FINGERPRINT_FIELDS},
        "rule_ids": sorted(rule_ids),
        "review_texts": list(review_texts),
    }
    if compare_time:
        # Compared as instants, so the client's offset does not matter.
        data["occurred_at"] = _aware(fields["occurred_at"])
    if source == UsageRecord.Source.IMPORT:
        data["import_chunk_id"] = str(fields.get("import_chunk_id"))
        data["source_message_ids"] = fields.get("source_message_ids", [])
    return data


def _existing_fingerprint(record: UsageRecord, compare_time: bool = True) -> dict:
    fields = {key: getattr(record, key) for key in [*_FINGERPRINT_FIELDS, "occurred_at"]}
    fields.update(import_chunk_id=record.import_chunk_id, source_message_ids=record.source_message_ids)
    return _fingerprint(record.project_id, record.operation_id, record.source, fields,
                        repo.rule_ids(record), repo.review_texts(record), compare_time)


def _save_new_records(items: list[_NewRecord], source: str) -> list[UsageRecord]:
    """Create records, reusing identical existing ones; conflict otherwise."""

    def attempt():
        now = timezone.now()
        saved = {}
        with transaction.atomic():
            # Write in id order so concurrent batches take row locks in the
            # same order and cannot deadlock each other.
            for item in sorted(items, key=lambda item: item.id):
                existing = repo.get_record(item.id, lock=True)
                if existing is not None:
                    expected = _fingerprint(
                        item.fields["project_id"], item.fields["operation_id"], source,
                        item.fields, [r.rule_id for r in item.rules], item.review_texts,
                        item.compare_time,
                    )
                    if _existing_fingerprint(existing, item.compare_time) != expected:
                        raise DuplicateConflict(
                            "此记录已存在且内容不同；请改用修改接口。", record_id=str(item.id)
                        )
                    saved[item.id] = existing
                    continue
                record = repo.create_record(
                    id=item.id, source=source, confirmed_at=now, created_at=now,
                    updated_at=now, **item.fields,
                )
                repo.add_rule_snapshots(record, item.rules, now)
                repo.add_review_items(record, item.review_texts, now)
                saved[item.id] = record
        return [saved[item.id] for item in items]

    try:
        return attempt()
    except IntegrityError:
        # A concurrent request inserted the same id first; compare with it.
        return attempt()


def confirm_draft(draft: DraftBatch, confirmation: Confirmation, catalog: RuleCatalog,
                  *, source: str = UsageRecord.Source.AGENT, import_chunk_id=None) -> list[UsageRecord]:
    """Persist the activities the user adopted. Unselected ones are dropped."""
    errors = []
    if confirmation.operation_id != draft.operation_id:
        errors.append(field_error("operation_id", "与草稿的 operation_id 不一致"))
    if confirmation.project_id != draft.project_id:
        errors.append(field_error("project_id", "与草稿所属项目不一致"))
    if errors:
        raise ValidationFailed("确认内容与草稿不一致", errors)
    require_project(draft.project_id)

    items = []
    for index, choice in enumerate(confirmation.activities):
        loc = ["activities", index]
        try:
            activity = draft.activity(choice.activity_id)
        except KeyError:
            raise ValidationFailed("候选活动不存在", [field_error([*loc, "activity_id"], "不属于此草稿")])

        def pick(name, default):
            value = getattr(choice, name)
            return default if value is None else value

        fields = {
            "project_id": draft.project_id,
            "operation_id": draft.operation_id,
            "work_summary": pick("work_summary", activity.work_summary),
            "work_type": pick("work_type", activity.work_type),
            "mapping_status": pick("mapping_status", activity.mapping_status),
            "reason": pick("reason", activity.reason),
            "adopted_scope": pick("adopted_scope", activity.suggested_scope),
            "adoption_extent": choice.adoption_extent,
            "agent_name": draft.agent_name,
            "model_name": draft.model_name,
            "occurred_at": _aware(activity.occurred_at or draft.occurred_at),
            "note": choice.note,
        }
        if import_chunk_id is not None:
            fields["import_chunk_id"] = import_chunk_id
            fields["source_message_ids"] = activity.source_message_ids
        if not fields["adopted_scope"]:
            raise ValidationFailed("缺少采用范围", [field_error([*loc, "adopted_scope"], "请填写实际采用范围")])
        rule_ids = pick("matched_rule_ids", activity.matched_rule_ids)
        _check_mapping(fields["mapping_status"], rule_ids, fields["reason"], loc)
        known = {ref.rule_id: ref for ref in activity.rules}
        rules = _resolve_rules(rule_ids, known, catalog, [*loc, "matched_rule_ids"])
        texts = pick("review_items", [item.text for item in activity.review_items])
        items.append(_NewRecord(activity.id, fields, rules, texts))

    return _save_new_records(items, source)


def create_manual_record(data: ManualRecordInput, catalog: RuleCatalog) -> UsageRecord:
    require_project(data.project_id)
    rules = _resolve_rules(data.matched_rule_ids, {}, catalog, ["matched_rule_ids"])
    fields = {
        "project_id": data.project_id,
        "operation_id": data.operation_id,
        "work_summary": data.work_summary,
        "work_type": data.work_type,
        "mapping_status": data.mapping_status,
        "reason": data.reason,
        "adopted_scope": data.adopted_scope,
        "adoption_extent": data.adoption_extent,
        "agent_name": data.agent_name,
        "model_name": data.model_name,
        "occurred_at": _aware(data.occurred_at) or timezone.now(),
        "note": data.note,
    }
    return _save_new_records(
        [_NewRecord(data.record_id, fields, rules, list(data.review_items),
                    compare_time=data.occurred_at is not None)],
        UsageRecord.Source.MANUAL,
    )[0]


# --- Edits ------------------------------------------------------------------


def _lock_record(record_id, expected_version: Optional[int]) -> UsageRecord:
    record = repo.get_record(record_id, lock=True)
    if record is None:
        raise NotFound("记录不存在")
    if expected_version is not None and record.version != expected_version:
        raise VersionConflict(
            "记录已被修改，请重新加载后再操作。", current_version=record.version
        )
    return record


def update_record(record_id, patch: RecordPatch, catalog: RuleCatalog) -> UsageRecord:
    changes = patch.model_dump(exclude_unset=True, exclude={"expected_version"})
    if changes.get("occurred_at") is not None:
        changes["occurred_at"] = _aware(changes["occurred_at"])
    with transaction.atomic():
        record = _lock_record(record_id, patch.expected_version)
        now = timezone.now()
        current_rules = repo.rule_ids(record)

        changed = set()
        for key, value in changes.items():
            if value is None:
                continue
            if key == "matched_rule_ids":
                if set(value) != set(current_rules):
                    changed.add(key)
            elif getattr(record, key) != value:
                changed.add(key)
        if not changed:
            return record

        if "adoption_extent" in changed and changes["adoption_extent"] == "partial" \
                and changes.get("adopted_scope") is None:
            raise ValidationFailed("部分采用需要填写范围", [field_error(
                "adopted_scope", "改为部分采用时请同时填写实际采用范围")])

        new_rules = changes.get("matched_rule_ids") if "matched_rule_ids" in changed else current_rules
        status = changes.get("mapping_status") or record.mapping_status
        reason = changes["reason"] if changes.get("reason") is not None else record.reason
        _check_mapping(status, new_rules, reason, ["mapping_status"])

        if "matched_rule_ids" in changed:
            added = [rule_id for rule_id in new_rules if rule_id not in current_rules]
            refs = _resolve_rules(added, {}, catalog, ["matched_rule_ids"])
            repo.remove_rule_snapshots(record, set(current_rules) - set(new_rules))
            repo.add_rule_snapshots(record, refs, now)

        for key in changed - {"matched_rule_ids"}:
            setattr(record, key, changes[key])

        if changed & set(RECORD_CONTENT_FIELDS):
            repo.reset_review_items(record, now)

        record.version += 1
        record.updated_at = now
        record.save()
        return record


def delete_record(record_id, expected_version: Optional[int] = None) -> None:
    with transaction.atomic():
        record = _lock_record(record_id, expected_version)
        record.delete()


def add_review_item(record_id, data: ReviewItemCreate) -> tuple[UsageRecord, ReviewItem]:
    with transaction.atomic():
        record = _lock_record(record_id, data.expected_version)
        now = timezone.now()
        (item,) = repo.add_review_items(record, [data.text], now)
        record.version += 1
        record.updated_at = now
        record.save(update_fields=["version", "updated_at"])
        return record, item


def update_review_item(record_id, item_id, data: ReviewItemPatch) -> tuple[UsageRecord, ReviewItem]:
    with transaction.atomic():
        record = _lock_record(record_id, data.expected_version)
        item = repo.get_review_item(record, item_id)
        if item is None:
            raise NotFound("核查项不存在")
        now = timezone.now()
        bump = False
        if data.text is not None and data.text != item.text:
            item.text = data.text
            item.checked = False
            item.checked_at = None
            bump = True
        if data.note is not None:
            item.note = data.note
        if data.checked is not None and data.checked != item.checked:
            item.checked = data.checked
            item.checked_at = now if data.checked else None
        item.updated_at = now
        item.save()
        if bump:
            record.version += 1
        record.updated_at = now
        record.save(update_fields=["version", "updated_at"])
        return record, item


def delete_review_item(record_id, item_id, expected_version: int) -> UsageRecord:
    with transaction.atomic():
        record = _lock_record(record_id, expected_version)
        item = repo.get_review_item(record, item_id)
        if item is None:
            raise NotFound("核查项不存在")
        item.delete()
        record.version += 1
        record.updated_at = timezone.now()
        record.save(update_fields=["version", "updated_at"])
        return record


# --- Queries and serialisation ---------------------------------------------


def review_status(total: int, checked: int) -> str:
    if total == 0:
        return "not_configured"
    if checked == 0:
        return "pending"
    if checked < total:
        return "in_progress"
    return "completed"


def review_progress(record: UsageRecord) -> dict:
    total = getattr(record, "review_total", None)
    checked = getattr(record, "review_checked", None)
    if total is None or checked is None:
        items = list(record.review_items.all())
        total, checked = len(items), sum(1 for item in items if item.checked)
    status = review_status(total, checked)
    return {"total": total, "checked": checked, "status": status,
            "label": REVIEW_STATUS_LABELS[status]}


def list_records(project_id, **filters):
    require_project(project_id)
    status = filters.get("review_status")
    if status and status not in (*REVIEW_STATUSES, "unchecked"):
        raise ValidationFailed("未知的核查状态", [field_error("review_status", f"不支持的取值：{status}")])
    return list(repo.query_records(project_id, **filters))


def get_record_detail(record_id) -> UsageRecord:
    record = repo.record_detail(record_id)
    if record is None:
        raise NotFound("记录不存在")
    return record


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def serialize_project(project: Project) -> dict:
    data = {
        "id": str(project.id),
        "name": project.name,
        "project_type": project.project_type,
        "project_type_label": project.get_project_type_display(),
        "description": project.description,
        "requirements": project.requirements,
        "created_at": _iso(project.created_at),
        "updated_at": _iso(project.updated_at),
    }
    if hasattr(project, "record_count"):
        data["record_count"] = project.record_count
    return data


def serialize_review_item(item: ReviewItem) -> dict:
    return {
        "id": str(item.id),
        "text": item.text,
        "position": item.position,
        "checked": item.checked,
        "checked_at": _iso(item.checked_at),
        "note": item.note,
        "updated_at": _iso(item.updated_at),
    }


def serialize_record(record: UsageRecord) -> dict:
    return {
        "id": str(record.id),
        "project_id": str(record.project_id),
        "operation_id": str(record.operation_id),
        "source": record.source,
        "import_source": ({
            "batch_id": str(record.import_chunk.conversation.batch_id),
            "conversation": record.import_chunk.conversation.title,
            "file": record.import_chunk.conversation.source_file,
            "chunk_id": str(record.import_chunk_id), "message_ids": record.source_message_ids,
            "analysis_model": record.import_chunk.analysis_model,
        } if record.import_chunk_id else None),
        "work_summary": record.work_summary,
        "work_type": record.work_type,
        "work_type_label": WORK_TYPE_LABELS[record.work_type],
        "mapping_status": record.mapping_status,
        "mapping_status_label": MAPPING_STATUS_LABELS[record.mapping_status],
        "reason": record.reason,
        "adopted_scope": record.adopted_scope,
        "adoption_extent": record.adoption_extent,
        "adoption_extent_label": ADOPTION_EXTENT_LABELS[record.adoption_extent],
        "agent_name": record.agent_name,
        "model_name": record.model_name,
        "occurred_at": _iso(record.occurred_at),
        "confirmed_at": _iso(record.confirmed_at),
        "note": record.note,
        "version": record.version,
        "created_at": _iso(record.created_at),
        "updated_at": _iso(record.updated_at),
        "rules": [
            {
                "rule_id": rule.rule_id,
                "rule_version": rule.rule_version,
                "title": rule.rule_title,
                "usage_level": rule.usage_level,
                "text": rule.text_snapshot,
                "source_ref": rule.source_ref,
                "source_url": rule.source_url,
            }
            for rule in record.rules.all()
        ],
        "review_items": [serialize_review_item(item) for item in record.review_items.all()],
        "review_progress": review_progress(record),
    }


# --- Export -----------------------------------------------------------------


def export_project(project_id, fmt: str = "markdown") -> str:
    project = require_project(project_id)
    records = list(repo.query_records(project_id))
    records.sort(key=lambda r: (r.occurred_at, str(r.id)))
    exported_at = timezone.now()
    if fmt == "json":
        return json.dumps({
            "project": serialize_project(project),
            "exported_at": exported_at.isoformat(),
            "records": [serialize_record(record) for record in records],
        }, ensure_ascii=False, indent=2)
    if fmt != "markdown":
        raise ValidationFailed("不支持的导出格式", [field_error("format", f"不支持的取值：{fmt}")])
    return _render_markdown(project, records, exported_at)


def _local(value: datetime) -> str:
    return timezone.localtime(value).strftime("%Y-%m-%d %H:%M")


def _render_markdown(project: Project, records: list[UsageRecord], exported_at: datetime) -> str:
    lines = [
        f"# {project.name}：AI 使用说明",
        "",
        f"- 项目类别：{project.get_project_type_display()}",
        f"- 导出时间：{_local(exported_at)}",
        f"- 使用记录：{len(records)} 条",
        "",
        "本说明由 ScholarTrace 根据用户确认采用的 AI 工作整理，提交前请自行审阅。",
        "",
        "## 使用说明",
        "",
    ]
    if not records:
        lines += ["目前没有已确认的使用记录。", ""]
    pending = []
    for number, record in enumerate(records, start=1):
        progress = review_progress(record)
        lines.append(f"### {number}. {WORK_TYPE_LABELS[record.work_type]}：{record.work_summary}")
        lines.append("")
        lines.append(
            f"- 采用范围：{record.adopted_scope}（{ADOPTION_EXTENT_LABELS[record.adoption_extent]}）"
        )
        lines.append(f"- 发生时间：{_local(record.occurred_at)}")
        # The built-in analysis writes an internal agent id; show it in plain words.
        agent = "ScholarTrace 分析" if record.agent_name == "scholar-trace-llm" else record.agent_name
        tool = " / ".join(filter(None, [agent, record.model_name]))
        if tool:
            lines.append(f"- 使用工具：{tool}")
        if record.source == UsageRecord.Source.MANUAL:
            lines.append("- 来源：手动补记")
        if record.import_chunk_id:
            lines.append(f"- 来源：聊天记录导入，{record.import_chunk.conversation.title}，消息 {', '.join(record.source_message_ids)}")
        rules = list(record.rules.all())
        if rules:
            lines.append("- 条款依据：")
            for rule in rules:
                level = f"（{rule.usage_level}）" if rule.usage_level else ""
                lines.append(f"  - {rule.rule_title}{level}，{rule.source_ref}")
        if record.mapping_status != UsageRecord.MappingStatus.MATCHED:
            lines.append(f"- 条款状态：{MAPPING_STATUS_LABELS[record.mapping_status]}，待补充")
        if record.reason:
            lines.append(f"- 归类理由：{record.reason}")
        if record.note:
            lines.append(f"- 备注：{record.note}")
        lines.append(
            f"- 核查进度：已检查 {progress['checked']}／{progress['total']} 项（{progress['label']}）"
        )
        for item in record.review_items.all():
            lines.append(f"  - [{'x' if item.checked else ' '}] {item.text}")
            if item.note:
                lines.append(f"    - 核查备注：{item.note}")
            if not item.checked:
                pending.append((number, record, item))
        lines.append("")

    lines += ["## 待核查清单", ""]
    unconfigured = [(n, r) for n, r in enumerate(records, start=1)
                    if review_progress(r)["status"] == "not_configured"]
    if not pending and not unconfigured:
        lines.append("所有记录的核查项均已勾选。")
    for number, record, item in pending:
        lines.append(f"- [ ] 第 {number} 条（{record.work_summary}）：{item.text}")
    for number, record in unconfigured:
        lines.append(f"- 第 {number} 条（{record.work_summary}）尚未设置核查项")
    lines.append("")
    return "\n".join(lines)
