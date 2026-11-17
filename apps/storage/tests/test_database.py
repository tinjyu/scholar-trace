"""Exercise real PostgreSQL constraints, not only Django form validation."""

import uuid

from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.storage.models import Project, RecordRule, ReviewItem, UsageRecord


class DatabaseIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.project = Project.objects.create(name="計算機倫理大作業", project_type=Project.Type.COURSEWORK)

    def record(self, **overrides):
        fields = {
            "project": self.project,
            "work_summary": "潤色論文第 2 節",
            "adopted_scope": "第 2 節前兩段",
            "adoption_extent": UsageRecord.AdoptionExtent.PARTIAL,
            "confirmed_at": timezone.now(),
        }
        fields.update(overrides)
        return UsageRecord.objects.create(**fields)

    def rule(self, record, **overrides):
        fields = {
            "record": record,
            "rule_id": "test.polishing",
            "rule_version": "test-v1",
            "rule_title": "測試用潤色條款",
            "text_snapshot": "僅供自動化測試，並非指南原文。",
            "source_ref": "測試資料",
        }
        fields.update(overrides)
        return RecordRule.objects.create(**fields)

    def assert_database_rejects(self, action):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                action()
                # Django's PostgreSQL foreign keys are initially deferred.
                connection.check_constraints()

    def test_partial_adoption_and_multiple_activities_round_trip(self):
        operation_id = uuid.uuid4()
        first = self.record(operation_id=operation_id)
        second = self.record(operation_id=operation_id, work_summary="文獻比較")
        self.rule(first)
        item = ReviewItem.objects.create(record=first, text="確認沒有改變原意", position=0)
        first.refresh_from_db()
        self.assertEqual(first.adopted_scope, "第 2 節前兩段")
        self.assertEqual(first.adoption_extent, UsageRecord.AdoptionExtent.PARTIAL)
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(self.project.records.filter(operation_id=operation_id).count(), 2)
        self.assertFalse(item.checked)
        self.assertIsNone(item.checked_at)
        self.assertTrue(timezone.is_aware(first.confirmed_at))
        self.assertEqual(first.version, 1)

    def test_rule_snapshot_does_not_follow_project_edits(self):
        record = self.record()
        rule = self.rule(record, text_snapshot="  保留當時條款的原始文字與空白。\n")
        original = rule.text_snapshot
        Project.objects.filter(pk=self.project.pk).update(requirements="新增課程要求")
        rule.refresh_from_db()
        self.assertEqual(rule.text_snapshot, original)

    def test_duplicate_names_and_unclassified_adopted_work_are_allowed(self):
        Project.objects.create(name=self.project.name)
        record = self.record()
        self.assertEqual(record.work_type, UsageRecord.WorkType.UNCLASSIFIED)
        self.assertEqual(record.mapping_status, UsageRecord.MappingStatus.NEEDS_CONTEXT)
        self.assertEqual(record.rules.count(), 0)

    def test_confirmation_time_must_be_explicit(self):
        self.assert_database_rejects(lambda: self.record(confirmed_at=None))

    def test_required_text_cannot_bypass_validation_with_direct_orm_update(self):
        record = self.record()
        rule = self.rule(record)
        item = ReviewItem.objects.create(record=record, text="核查原意", position=0)
        targets = [
            (Project.objects.filter(pk=self.project.pk), "name"),
            (UsageRecord.objects.filter(pk=record.pk), "work_summary"),
            (UsageRecord.objects.filter(pk=record.pk), "adopted_scope"),
            (ReviewItem.objects.filter(pk=item.pk), "text"),
            *[(RecordRule.objects.filter(pk=rule.pk), field) for field in
              ["rule_id", "rule_version", "rule_title", "text_snapshot", "source_ref"]],
        ]
        for queryset, field in targets:
            with self.subTest(model=queryset.model.__name__, field=field):
                self.assert_database_rejects(lambda: queryset.update(**{field: "   "}))

    def test_unknown_enumerations_are_blocked_by_database(self):
        record = self.record()
        targets = [(Project.objects.filter(pk=self.project.pk), "project_type")]
        targets.extend((UsageRecord.objects.filter(pk=record.pk), field) for field in
                       ["source", "work_type", "mapping_status", "adoption_extent"])
        for queryset, field in targets:
            with self.subTest(field=field):
                self.assert_database_rejects(lambda: queryset.update(**{field: "invalid"}))

    def test_matched_record_requires_explanation(self):
        self.assert_database_rejects(lambda: self.record(mapping_status="matched", reason="   "))
        record = self.record(mapping_status="matched", reason="已有初稿，修改語法和表達。")
        self.rule(record)

    def test_record_version_starts_at_one(self):
        self.assert_database_rejects(lambda: self.record(version=0))
        self.assert_database_rejects(lambda: self.record(version=-1))

    def test_rule_reference_is_unique_per_record(self):
        record = self.record()
        self.rule(record)
        self.assert_database_rejects(lambda: self.rule(record, rule_version="test-v2"))
        self.rule(self.record())

    def test_review_order_is_nonnegative_and_unique_within_record(self):
        record = self.record()
        ReviewItem.objects.create(record=record, text="第一項", position=0)
        self.assert_database_rejects(
            lambda: ReviewItem.objects.create(record=record, text="重複順序", position=0)
        )
        self.assert_database_rejects(
            lambda: ReviewItem.objects.create(record=record, text="負數順序", position=-1)
        )
        ReviewItem.objects.create(record=self.record(), text="其他記錄可從零開始", position=0)

    def test_review_checked_flag_and_timestamp_must_agree(self):
        record = self.record()
        self.assert_database_rejects(lambda: ReviewItem.objects.create(
            record=record, text="核查", position=0, checked=True
        ))
        self.assert_database_rejects(lambda: ReviewItem.objects.create(
            record=record, text="核查", position=0, checked=False, checked_at=timezone.now()
        ))
        item = ReviewItem.objects.create(record=record, text="核查", position=0)
        ReviewItem.objects.filter(pk=item.pk).update(checked=True, checked_at=timezone.now())
        item.refresh_from_db()
        self.assertTrue(item.checked)
        self.assertIsNotNone(item.checked_at)

    def test_orphaned_foreign_keys_are_rejected(self):
        self.assert_database_rejects(lambda: self.record(project_id=uuid.uuid4(), project=None))
        record = self.record()
        self.assert_database_rejects(lambda: UsageRecord.objects.filter(pk=record.pk).update(project_id=uuid.uuid4()))
        self.assert_database_rejects(lambda: self.rule(None, record_id=uuid.uuid4()))
        self.assert_database_rejects(lambda: ReviewItem.objects.create(
            record_id=uuid.uuid4(), text="沒有父記錄", position=0
        ))

    def test_project_protection_and_orm_child_cascade(self):
        record = self.record()
        self.rule(record)
        ReviewItem.objects.create(record=record, text="核查", position=0)
        with self.assertRaises(ProtectedError):
            self.project.delete()
        record.delete()
        self.assertEqual(RecordRule.objects.count(), 0)
        self.assertEqual(ReviewItem.objects.count(), 0)
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())

    def test_atomic_write_does_not_leave_half_a_record(self):
        record_id = uuid.uuid4()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                record = self.record(id=record_id)
                self.rule(record)
                ReviewItem.objects.create(record=record, text="   ", position=0)
        self.assertFalse(UsageRecord.objects.filter(pk=record_id).exists())
        self.assertFalse(RecordRule.objects.filter(record_id=record_id).exists())
