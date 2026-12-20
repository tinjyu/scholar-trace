"""Persisted academic AI use; unconfirmed drafts belong outside these tables.

Database checks enforce individual rows and relationships. Confirmation,
cross-table rule matching, editing/versioning and review resets will be handled
by the storage service described in PLAN.md, not by calling model.save directly.
"""

import uuid

from django.db import models
from django.db.models.functions import Length, Trim
from django.db.models.lookups import GreaterThan
from django.utils import timezone


def nonblank(field):
    # PostgreSQL TRIM(text) is equivalent to btrim(text).
    return GreaterThan(Length(Trim(field)), models.Value(0))


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        for field in self._meta.concrete_fields:
            if isinstance(field, (models.CharField, models.TextField)):
                value = getattr(self, field.attname)
                if isinstance(value, str):
                    setattr(self, field.attname, value.strip())


class Project(TimestampedModel):
    class Type(models.TextChoices):
        COURSEWORK = "coursework", "大作业"
        PAPER = "paper", "论文"
        THESIS = "thesis", "学位论文"
        OTHER = "other", "其他"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    project_type = models.CharField(max_length=24, choices=Type, default=Type.OTHER)
    description = models.TextField(blank=True, default="")
    requirements = models.TextField(blank=True, default="")

    class Meta:
        db_table = "projects"
        ordering = ["-created_at", "id"]
        constraints = [
            models.CheckConstraint(condition=nonblank("name"), name="project_name_nonblank"),
            models.CheckConstraint(
                condition=models.Q(project_type__in=["coursework", "paper", "thesis", "other"]),
                name="project_type_valid",
            ),
        ]

    def __str__(self):
        return self.name


class UsageRecord(TimestampedModel):
    class Source(models.TextChoices):
        AGENT = "agent", "Agent 接入"
        MANUAL = "manual", "手动补记"
        IMPORT = "import", "聊天记录导入"

    class WorkType(models.TextChoices):
        LITERATURE_REVIEW = "literature_review", "文献工作"
        IDEA_DEVELOPMENT = "idea_development", "构思讨论"
        DATA_ANALYSIS = "data_analysis", "数据整理分析"
        CODE_ASSISTANCE = "code_assistance", "代码辅助"
        TEXT_DRAFTING = "text_drafting", "文字初稿"
        TEXT_POLISHING = "text_polishing", "润色"
        TRANSLATION = "translation", "翻译"
        OTHER = "other", "其他"
        UNCLASSIFIED = "unclassified", "待分类"

    class MappingStatus(models.TextChoices):
        MATCHED = "matched", "已匹配条款"
        UNMATCHED = "unmatched", "未匹配条款"
        NEEDS_CONTEXT = "needs_context", "需要背景或人工判断"

    class AdoptionExtent(models.TextChoices):
        FULL = "full", "全部采用"
        PARTIAL = "partial", "部分采用"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="records")
    operation_id = models.UUIDField(default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=16, choices=Source, default=Source.AGENT)
    import_chunk = models.ForeignKey("ImportChunk", on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="records")
    source_message_ids = models.JSONField(default=list, blank=True)
    work_summary = models.TextField()
    work_type = models.CharField(max_length=40, choices=WorkType, default=WorkType.UNCLASSIFIED)
    mapping_status = models.CharField(
        max_length=24, choices=MappingStatus, default=MappingStatus.NEEDS_CONTEXT
    )
    reason = models.TextField(blank=True, default="")
    adopted_scope = models.TextField()
    adoption_extent = models.CharField(max_length=16, choices=AdoptionExtent, default=AdoptionExtent.FULL)
    agent_name = models.CharField(max_length=120, blank=True, default="")
    model_name = models.CharField(max_length=200, blank=True, default="")
    occurred_at = models.DateTimeField(default=timezone.now)
    confirmed_at = models.DateTimeField()
    note = models.TextField(blank=True, default="")
    version = models.IntegerField(default=1)

    class Meta:
        db_table = "records"
        ordering = ["-occurred_at", "id"]
        indexes = [
            models.Index(fields=["project", "-occurred_at", "id"], name="record_project_time_idx"),
            models.Index(fields=["project", "work_type", "-occurred_at"], name="record_project_type_idx"),
            models.Index(fields=["project", "operation_id"], name="record_project_op_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=nonblank("work_summary"), name="record_summary_nonblank"),
            models.CheckConstraint(condition=nonblank("adopted_scope"), name="record_scope_nonblank"),
            models.CheckConstraint(condition=models.Q(version__gte=1), name="record_version_positive"),
            models.CheckConstraint(
                condition=models.Q(source__in=["agent", "manual", "import"]), name="record_source_valid"
            ),
            models.CheckConstraint(
                condition=models.Q(work_type__in=[
                    "literature_review", "idea_development", "data_analysis", "code_assistance",
                    "text_drafting", "text_polishing", "translation", "other", "unclassified",
                ]),
                name="record_work_type_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(mapping_status__in=["matched", "unmatched", "needs_context"]),
                name="record_mapping_status_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(adoption_extent__in=["full", "partial"]),
                name="record_adoption_extent_valid",
            ),
            models.CheckConstraint(
                condition=~models.Q(mapping_status="matched") | nonblank("reason"),
                name="record_matched_reason_nonblank",
            ),
        ]

    def __str__(self):
        return self.work_summary[:100]


class RecordRule(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(UsageRecord, on_delete=models.CASCADE, related_name="rules")
    rule_id = models.CharField(max_length=128)
    rule_version = models.CharField(max_length=64)
    rule_title = models.CharField(max_length=255)
    usage_level = models.CharField(max_length=80, blank=True, default="")
    text_snapshot = models.TextField()
    source_ref = models.TextField()
    source_url = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        db_table = "record_rules"
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(fields=["record", "rule_id"], name="rule_record_rule_unique"),
            *[
                models.CheckConstraint(condition=nonblank(field), name=f"rule_{field}_nonblank")
                for field in ["rule_id", "rule_version", "rule_title", "text_snapshot", "source_ref"]
            ],
        ]

    def clean(self):
        super().clean()
        for name in ["rule_id", "rule_version", "rule_title", "source_ref"]:
            setattr(self, name, getattr(self, name).strip())
        # Keep text_snapshot exactly as supplied by the local rule catalogue.

    def __str__(self):
        return self.rule_title


class ReviewItem(TimestampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(UsageRecord, on_delete=models.CASCADE, related_name="review_items")
    text = models.TextField()
    position = models.IntegerField()
    checked = models.BooleanField(default=False)
    checked_at = models.DateTimeField(null=True, blank=True, default=None)
    note = models.TextField(blank=True, default="")

    class Meta:
        db_table = "review_items"
        ordering = ["position", "id"]
        indexes = [models.Index(fields=["record", "checked"], name="review_record_checked_idx")]
        constraints = [
            models.UniqueConstraint(fields=["record", "position"], name="review_record_position_unique"),
            models.CheckConstraint(condition=nonblank("text"), name="review_text_nonblank"),
            models.CheckConstraint(condition=models.Q(position__gte=0), name="review_position_nonnegative"),
            models.CheckConstraint(
                condition=(models.Q(checked=True, checked_at__isnull=False)
                           | models.Q(checked=False, checked_at__isnull=True)),
                name="review_checked_time_consistent",
            ),
        ]

    def __str__(self):
        return self.text[:100]


class ChatImport(TimestampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="chat_imports")
    filename = models.CharField(max_length=255)
    fingerprint = models.CharField(max_length=64)
    context = models.TextField(blank=True, default="")
    notes = models.JSONField(default=list)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["project", "fingerprint"], name="chat_import_project_unique")]


class ImportedConversation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(ChatImport, on_delete=models.CASCADE, related_name="conversations")
    position = models.PositiveIntegerField()
    title = models.CharField(max_length=200)
    source_file = models.CharField(max_length=255)
    source_tool = models.CharField(max_length=120, blank=True, default="")
    source_model = models.CharField(max_length=200, blank=True, default="")
    external_id = models.CharField(max_length=512, blank=True, default="")
    messages = models.JSONField(default=list)
    notes = models.JSONField(default=list)

    class Meta:
        ordering = ["position"]


class ImportChunk(TimestampedModel):
    class Status(models.TextChoices):
        PENDING = "pending", "等待分析"
        QUEUED = "queued", "排队中"
        RUNNING = "running", "分析中"
        DONE = "done", "分析完成"
        SKIPPED = "skipped", "已跳过"
        PAUSED = "paused", "已暂停"
        FAILED = "failed", "分析失败"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(ImportedConversation, on_delete=models.CASCADE, related_name="chunks")
    position = models.PositiveIntegerField()
    messages = models.JSONField(default=list)
    context_messages = models.JSONField(default=list)
    operation_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=16, choices=Status, default=Status.PENDING, db_index=True)
    draft_data = models.JSONField(default=dict)
    ignored_activity_ids = models.JSONField(default=list)
    analysis_model = models.CharField(max_length=200, blank=True, default="")
    error = models.TextField(blank=True, default="")
    attempts = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["conversation__position", "position"]
        constraints = [models.UniqueConstraint(fields=["conversation", "position"], name="import_chunk_position_unique")]
