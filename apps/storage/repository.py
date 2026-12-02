"""ORM access for persisted records. Business rules live in service.py."""

from __future__ import annotations

import uuid
from typing import Iterable, Optional

from django.db.models import Count, F, Max, Q, QuerySet

from apps.contracts import RuleRef

from .models import Project, RecordRule, ReviewItem, UsageRecord


def projects_with_counts() -> QuerySet[Project]:
    return Project.objects.annotate(record_count=Count("records", distinct=True))


def get_project(project_id) -> Optional[Project]:
    return Project.objects.filter(pk=project_id).first()


def get_record(record_id, *, lock: bool = False) -> Optional[UsageRecord]:
    queryset = UsageRecord.objects.all()
    if lock:
        queryset = queryset.select_for_update()
    return queryset.filter(pk=record_id).first()


def with_review_counts(queryset: QuerySet[UsageRecord]) -> QuerySet[UsageRecord]:
    """Annotate review totals counted by review_items.id.

    ``distinct=True`` keeps counts correct even when the queryset is later
    joined with record_rules.
    """
    return queryset.select_related("import_chunk__conversation").annotate(
        review_total=Count("review_items__id", distinct=True),
        review_checked=Count(
            "review_items__id", filter=Q(review_items__checked=True), distinct=True
        ),
    )


REVIEW_STATUS_FILTERS = {
    "not_configured": Q(review_total=0),
    "pending": Q(review_total__gt=0, review_checked=0),
    "in_progress": Q(review_checked__gt=0, review_checked__lt=F("review_total")),
    "completed": Q(review_total__gt=0, review_checked=F("review_total")),
    # "Records to review" covers the first three states.
    "unchecked": Q(review_total=0) | Q(review_checked__lt=F("review_total")),
}


def query_records(
    project_id,
    *,
    work_type: Optional[str] = None,
    mapping_status: Optional[str] = None,
    review_status: Optional[str] = None,
    operation_id=None,
    search: Optional[str] = None,
) -> QuerySet[UsageRecord]:
    queryset = with_review_counts(UsageRecord.objects.filter(project_id=project_id))
    if work_type:
        queryset = queryset.filter(work_type=work_type)
    if mapping_status:
        queryset = queryset.filter(mapping_status=mapping_status)
    if operation_id:
        queryset = queryset.filter(operation_id=operation_id)
    if review_status:
        queryset = queryset.filter(REVIEW_STATUS_FILTERS[review_status])
    if search:
        queryset = queryset.filter(
            Q(work_summary__icontains=search)
            | Q(adopted_scope__icontains=search)
            | Q(note__icontains=search)
        )
    return queryset.order_by("-occurred_at", "id").prefetch_related("rules", "review_items")


def record_detail(record_id) -> Optional[UsageRecord]:
    return (
        with_review_counts(UsageRecord.objects.filter(pk=record_id))
        .select_related("project")
        .prefetch_related("rules", "review_items")
        .first()
    )


def create_record(**fields) -> UsageRecord:
    return UsageRecord.objects.create(**fields)


def add_rule_snapshots(record: UsageRecord, refs: Iterable[RuleRef], now) -> None:
    RecordRule.objects.bulk_create([
        RecordRule(
            record=record,
            rule_id=ref.rule_id,
            rule_version=ref.rule_version,
            rule_title=ref.title,
            usage_level=ref.usage_level,
            text_snapshot=ref.text,
            source_ref=ref.source_ref,
            source_url=ref.source_url,
            created_at=now,
        )
        for ref in refs
    ])


def remove_rule_snapshots(record: UsageRecord, rule_ids: Iterable[str]) -> None:
    RecordRule.objects.filter(record=record, rule_id__in=list(rule_ids)).delete()


def rule_ids(record: UsageRecord) -> list[str]:
    return list(record.rules.order_by("created_at", "id").values_list("rule_id", flat=True))


def add_review_items(record: UsageRecord, texts: Iterable[str], now) -> list[ReviewItem]:
    start = next_review_position(record)
    items = [
        ReviewItem(record=record, text=text, position=start + offset, created_at=now, updated_at=now)
        for offset, text in enumerate(texts)
    ]
    return ReviewItem.objects.bulk_create(items)


def next_review_position(record: UsageRecord) -> int:
    current = ReviewItem.objects.filter(record=record).aggregate(m=Max("position"))["m"]
    return 0 if current is None else current + 1


def review_texts(record: UsageRecord) -> list[str]:
    return list(record.review_items.order_by("position").values_list("text", flat=True))


def get_review_item(record: UsageRecord, item_id: uuid.UUID) -> Optional[ReviewItem]:
    return ReviewItem.objects.filter(record=record, pk=item_id).first()


def reset_review_items(record: UsageRecord, now) -> int:
    return ReviewItem.objects.filter(record=record, checked=True).update(
        checked=False, checked_at=None, updated_at=now
    )
