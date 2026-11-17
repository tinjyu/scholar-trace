"""Confirmation, editing and review workflows against PostgreSQL."""

import json
import threading
import time
import uuid
from unittest import mock
from datetime import datetime, timedelta, timezone as dt_timezone

from django.db import IntegrityError, connection
from django.test import TestCase, TransactionTestCase

from apps.contracts import (
    Confirmation,
    ManualRecordInput,
    ProjectInput,
    RecordPatch,
    ReviewItemCreate,
    ReviewItemDraft,
    ReviewItemPatch,
)
from apps.storage import repository, service
from apps.storage.models import Project, RecordRule, ReviewItem, UsageRecord
from tests.helpers import CATALOG, activity, draft


def confirmation(batch, *choices):
    return Confirmation(operation_id=batch.operation_id, project_id=batch.project_id,
                        activities=list(choices))


class ServiceTestCase(TestCase):
    def setUp(self):
        self.project = service.create_project(ProjectInput(name="計算機倫理論文", project_type="paper"))

    def confirm_polishing(self, **choice):
        batch = draft(self.project.id)
        polishing = batch.activities[1]
        records = service.confirm_draft(
            batch, confirmation(batch, {"activity_id": polishing.id, **choice}), CATALOG
        )
        return batch, records[0]

    def patch(self, record, **fields):
        record.refresh_from_db()
        return service.update_record(record.id, RecordPatch(expected_version=record.version, **fields), CATALOG)

    def check(self, record, item, checked=True):
        record.refresh_from_db()
        return service.update_review_item(
            record.id, item.id, ReviewItemPatch(expected_version=record.version, checked=checked)
        )


class ConfirmationTests(ServiceTestCase):
    def test_plan_walkthrough_only_partial_polishing_is_saved(self):
        batch, record = self.confirm_polishing(adoption_extent="partial", adopted_scope="第 2 節前兩段")
        self.assertEqual(UsageRecord.objects.count(), 1)
        self.assertEqual(record.id, batch.activities[1].id)
        self.assertEqual(record.operation_id, batch.operation_id)
        self.assertEqual(record.adoption_extent, "partial")
        self.assertEqual(record.adopted_scope, "第 2 節前兩段")
        self.assertEqual(record.source, "agent")
        self.assertEqual(record.agent_name, "test-agent")
        self.assertEqual(record.version, 1)
        self.assertIsNotNone(record.confirmed_at)
        self.assertEqual(list(record.rules.values_list("rule_id", flat=True)), ["test.polishing"])
        snapshot = record.rules.get()
        self.assertEqual(snapshot.rule_version, "test-v1")
        self.assertEqual(snapshot.usage_level, "需標註")
        items = list(record.review_items.all())
        self.assertEqual([i.position for i in items], [0, 1])
        self.assertTrue(all(not i.checked and i.checked_at is None for i in items))
        self.assertEqual(service.review_progress(record)["status"], "pending")

    def test_full_adoption_defaults_to_suggested_scope_and_both_activities(self):
        batch = draft(self.project.id)
        records = service.confirm_draft(batch, confirmation(
            batch, *({"activity_id": a.id} for a in batch.activities)
        ), CATALOG)
        self.assertEqual(len(records), 2)
        self.assertEqual({r.adopted_scope for r in records}, {"文獻綜述表", "論文第 2 節"})
        self.assertEqual(UsageRecord.objects.filter(operation_id=batch.operation_id).count(), 2)

    def test_empty_selection_creates_nothing(self):
        batch = draft(self.project.id)
        self.assertEqual(service.confirm_draft(batch, confirmation(batch), CATALOG), [])
        self.assertEqual(UsageRecord.objects.count(), 0)

    def test_missing_scope_is_rejected(self):
        batch = draft(self.project.id, activities=[activity(suggested_scope="")])
        with self.assertRaises(service.ValidationFailed) as ctx:
            service.confirm_draft(batch, confirmation(batch, {"activity_id": batch.activities[0].id}), CATALOG)
        self.assertEqual(ctx.exception.errors[0]["loc"], ["activities", 0, "adopted_scope"])

    def test_corrections_are_validated_and_snapshotted(self):
        batch, record = self.confirm_polishing(
            work_type="text_drafting", matched_rule_ids=["test.drafting"],
            reason="AI 產生了新段落。", review_items=["確認段落由本人重寫"], note="更正分類",
        )
        self.assertEqual(record.work_type, "text_drafting")
        self.assertEqual(record.rules.get().rule_id, "test.drafting")
        self.assertEqual(record.rules.get().usage_level, "禁止")
        self.assertEqual(list(record.review_items.values_list("text", flat=True)), ["確認段落由本人重寫"])
        self.assertEqual(record.note, "更正分類")

    def test_invalid_corrections_are_rejected(self):
        bad_choices = [
            {"matched_rule_ids": ["unknown.rule"]},
            {"matched_rule_ids": []},
            {"mapping_status": "unmatched"},
        ]
        for choice in bad_choices:
            with self.subTest(choice=choice), self.assertRaises(service.ValidationFailed):
                self.confirm_polishing(**choice)
        self.assertEqual(UsageRecord.objects.count(), 0)

    def test_unmatched_correction_with_rules_cleared_is_saved(self):
        _, record = self.confirm_polishing(mapping_status="unmatched", matched_rule_ids=[], reason="指南未涉及")
        self.assertEqual(record.rules.count(), 0)

    def test_project_and_operation_must_match_draft(self):
        batch = draft(self.project.id)
        other = service.create_project(ProjectInput(name="其他項目"))
        for overrides in [{"project_id": other.id}, {"operation_id": uuid.uuid4()}]:
            data = {"operation_id": batch.operation_id, "project_id": batch.project_id,
                    "activities": [{"activity_id": batch.activities[0].id}], **overrides}
            with self.subTest(overrides=overrides), self.assertRaises(service.ValidationFailed):
                service.confirm_draft(batch, Confirmation(**data), CATALOG)

    def test_unknown_activity_is_rejected(self):
        batch = draft(self.project.id)
        with self.assertRaises(service.ValidationFailed):
            service.confirm_draft(batch, confirmation(batch, {"activity_id": uuid.uuid4()}), CATALOG)

    def test_failure_in_one_activity_saves_nothing(self):
        batch = draft(self.project.id)
        choices = [{"activity_id": batch.activities[0].id},
                   {"activity_id": batch.activities[1].id, "matched_rule_ids": ["unknown.rule"]}]
        with self.assertRaises(service.ValidationFailed):
            service.confirm_draft(batch, confirmation(batch, *choices), CATALOG)
        self.assertEqual(UsageRecord.objects.count(), 0)

    def test_database_failure_rolls_back_whole_batch(self):
        batch = draft(self.project.id)
        # Bypass contract validation so the database CHECK fails on the second record.
        batch.activities[1].review_items = [ReviewItemDraft.model_construct(text="   ")]
        with self.assertRaises(IntegrityError):
            service.confirm_draft(batch, confirmation(
                batch, *({"activity_id": a.id} for a in batch.activities)), CATALOG)
        self.assertEqual(UsageRecord.objects.count(), 0)
        self.assertEqual(ReviewItem.objects.count(), 0)

    def test_retry_with_same_content_returns_existing_records(self):
        batch = draft(self.project.id)
        body = confirmation(batch, {"activity_id": batch.activities[1].id,
                                    "adoption_extent": "partial", "adopted_scope": "前兩段"})
        first = service.confirm_draft(batch, body, CATALOG)
        second = service.confirm_draft(batch, body, CATALOG)
        self.assertEqual([r.id for r in first], [r.id for r in second])
        self.assertEqual(second[0].confirmed_at, first[0].confirmed_at)
        self.assertEqual(UsageRecord.objects.count(), 1)
        self.assertEqual(ReviewItem.objects.count(), 2)
        self.assertEqual(RecordRule.objects.count(), 1)

    def test_retry_with_different_content_conflicts(self):
        batch = draft(self.project.id)
        polishing = batch.activities[1].id
        service.confirm_draft(batch, confirmation(batch, {"activity_id": polishing}), CATALOG)
        with self.assertRaises(service.DuplicateConflict):
            service.confirm_draft(batch, confirmation(
                batch, {"activity_id": polishing, "adoption_extent": "partial", "adopted_scope": "第一段"}
            ), CATALOG)
        record = UsageRecord.objects.get()
        self.assertEqual(record.adoption_extent, "full")

    def test_retry_of_draft_with_naive_time_returns_existing(self):
        batch = draft(self.project.id, occurred_at=datetime(2026, 10, 1, 8, 0))
        body = confirmation(batch, {"activity_id": batch.activities[1].id})
        (first,) = service.confirm_draft(batch, body, CATALOG)
        (again,) = service.confirm_draft(batch, body, CATALOG)
        self.assertEqual(first.id, again.id)

    def test_later_confirmation_of_another_activity_keeps_existing(self):
        batch = draft(self.project.id)
        service.confirm_draft(batch, confirmation(batch, {"activity_id": batch.activities[1].id}), CATALOG)
        records = service.confirm_draft(batch, confirmation(
            batch, *({"activity_id": a.id} for a in batch.activities)), CATALOG)
        self.assertEqual(len(records), 2)
        self.assertEqual(UsageRecord.objects.count(), 2)


class ManualRecordTests(ServiceTestCase):
    def manual(self, **overrides):
        data = {
            "record_id": uuid.uuid4(), "operation_id": uuid.uuid4(), "project_id": self.project.id,
            "work_summary": "用 AI 翻譯摘要", "work_type": "translation", "adopted_scope": "英文摘要",
            "occurred_at": datetime(2026, 10, 1, 8, 0, tzinfo=dt_timezone.utc),
            "review_items": ["核對術語翻譯"],
        }
        data.update(overrides)
        return ManualRecordInput(**data)

    def test_manual_record_keeps_history_time_and_source(self):
        record = service.create_manual_record(self.manual(), CATALOG)
        self.assertEqual(record.source, "manual")
        self.assertEqual(record.mapping_status, "needs_context")
        self.assertEqual(record.occurred_at, datetime(2026, 10, 1, 8, 0, tzinfo=dt_timezone.utc))
        self.assertGreater(record.confirmed_at, record.occurred_at)
        self.assertEqual(record.review_items.count(), 1)

    def test_manual_retry_and_conflict(self):
        data = self.manual()
        first = service.create_manual_record(data, CATALOG)
        again = service.create_manual_record(data, CATALOG)
        self.assertEqual(first.id, again.id)
        self.assertEqual(UsageRecord.objects.count(), 1)
        with self.assertRaises(service.DuplicateConflict):
            service.create_manual_record(data.model_copy(update={"adopted_scope": "全文"}), CATALOG)

    def test_manual_retry_with_different_time_or_tool_conflicts(self):
        data = self.manual(agent_name="Claude Code", model_name="model-a")
        service.create_manual_record(data, CATALOG)
        for update in [{"occurred_at": datetime(2026, 9, 1, 8, 0, tzinfo=dt_timezone.utc)},
                       {"agent_name": "Codex"}, {"model_name": "model-b"}]:
            with self.subTest(update=update), self.assertRaises(service.DuplicateConflict):
                service.create_manual_record(data.model_copy(update=update), CATALOG)
        # The same instant written with another offset is the same content.
        hong_kong = dt_timezone(timedelta(hours=8))
        same = data.model_copy(update={"occurred_at": datetime(2026, 10, 1, 16, 0, tzinfo=hong_kong)})
        self.assertEqual(service.create_manual_record(same, CATALOG).id, data.record_id)

    def test_manual_retry_without_time_does_not_compare_default_time(self):
        data = self.manual(occurred_at=None)
        first = service.create_manual_record(data, CATALOG)
        self.assertEqual(service.create_manual_record(data, CATALOG).id, first.id)

    def test_manual_matched_rules_are_validated(self):
        with self.assertRaises(service.ValidationFailed):
            service.create_manual_record(self.manual(
                mapping_status="matched", matched_rule_ids=["nope"], reason="x"), CATALOG)
        record = service.create_manual_record(self.manual(
            mapping_status="matched", matched_rule_ids=["test.polishing"], reason="潤色"), CATALOG)
        self.assertEqual(record.rules.get().rule_id, "test.polishing")

    def test_unknown_project(self):
        with self.assertRaises(service.NotFound):
            service.create_manual_record(self.manual(project_id=uuid.uuid4()), CATALOG)


class RecordEditTests(ServiceTestCase):
    def setUp(self):
        super().setUp()
        _, self.record = self.confirm_polishing()
        self.items = list(self.record.review_items.all())
        self.check(self.record, self.items[0])
        self.check(self.record, self.items[1])

    def checked_flags(self):
        return list(self.record.review_items.order_by("position").values_list("checked", flat=True))

    def test_stale_version_is_rejected(self):
        with self.assertRaises(service.VersionConflict) as ctx:
            service.update_record(self.record.id, RecordPatch(expected_version=5, note="x"), CATALOG)
        self.assertEqual(ctx.exception.extra["current_version"], 1)

    def test_content_edit_resets_all_review_items(self):
        for field, value in [("adopted_scope", "第 2 節第一段"), ("work_type", "text_drafting"),
                             ("reason", "更新理由"), ("work_summary", "改寫第 2 節")]:
            with self.subTest(field=field):
                self.check(self.record, self.items[0])
                before = UsageRecord.objects.get(pk=self.record.pk).version
                updated = self.patch(self.record, **{field: value})
                self.assertEqual(updated.version, before + 1)
                self.assertEqual(self.checked_flags(), [False, False])
                self.assertFalse(ReviewItem.objects.filter(checked_at__isnull=False).exists())

    def test_metadata_edit_keeps_review_results(self):
        updated = self.patch(self.record, note="補充說明", agent_name="other",
                             occurred_at=datetime.now(dt_timezone.utc) - timedelta(days=1))
        self.assertEqual(updated.version, 2)
        self.assertEqual(self.checked_flags(), [True, True])

    def test_noop_edit_does_not_bump_version(self):
        updated = self.patch(self.record, adopted_scope=self.record.adopted_scope)
        self.assertEqual(updated.version, 1)
        self.assertEqual(self.checked_flags(), [True, True])

    def test_rule_change_replaces_snapshots_and_resets(self):
        old = self.record.rules.get()
        RecordRule.objects.filter(pk=old.pk).update(text_snapshot="舊版快照")
        updated = self.patch(self.record, matched_rule_ids=["test.polishing", "test.literature"])
        self.assertEqual(updated.version, 2)
        self.assertEqual(self.checked_flags(), [False, False])
        texts = dict(updated.rules.values_list("rule_id", "text_snapshot"))
        self.assertEqual(texts["test.polishing"], "舊版快照")  # unchanged reference keeps snapshot
        self.assertIn("test.literature", texts)
        self.patch(self.record, matched_rule_ids=["test.literature"])
        self.assertEqual(list(updated.rules.values_list("rule_id", flat=True)), ["test.literature"])

    def test_inconsistent_mapping_edits_are_rejected(self):
        bad = [{"mapping_status": "unmatched"}, {"matched_rule_ids": []},
               {"matched_rule_ids": ["unknown.rule"]}, {"adoption_extent": "partial"},
               {"adoption_extent": "partial", "adopted_scope": None}]
        for fields in bad:
            with self.subTest(fields=fields), self.assertRaises(service.ValidationFailed):
                self.patch(self.record, **fields)
        self.record.refresh_from_db()
        self.assertEqual(self.record.version, 1)
        updated = self.patch(self.record, mapping_status="unmatched", matched_rule_ids=[])
        self.assertEqual(updated.rules.count(), 0)
        updated = self.patch(self.record, adoption_extent="partial", adopted_scope="第一段")
        self.assertEqual(updated.adoption_extent, "partial")

    def test_delete_record_cascades(self):
        service.delete_record(self.record.id, expected_version=1)
        self.assertEqual(UsageRecord.objects.count(), 0)
        self.assertEqual(ReviewItem.objects.count(), 0)
        with self.assertRaises(service.NotFound):
            service.delete_record(self.record.id)

    def test_delete_with_stale_version(self):
        with self.assertRaises(service.VersionConflict):
            service.delete_record(self.record.id, expected_version=9)


class ReviewItemTests(ServiceTestCase):
    def setUp(self):
        super().setUp()
        _, self.record = self.confirm_polishing()
        self.items = list(self.record.review_items.all())

    def test_check_and_uncheck(self):
        record, item = self.check(self.record, self.items[0])
        self.assertTrue(item.checked)
        self.assertIsNotNone(item.checked_at)
        self.assertEqual(record.version, 1)
        self.assertGreaterEqual(record.updated_at, item.updated_at)
        self.assertEqual(service.review_progress(service.get_record_detail(record.id))["status"], "in_progress")
        record, item = self.check(self.record, self.items[0], checked=False)
        self.assertFalse(item.checked)
        self.assertIsNone(item.checked_at)

    def test_check_with_stale_version_is_rejected(self):
        service.add_review_item(self.record.id, ReviewItemCreate(expected_version=1, text="新事項"))
        with self.assertRaises(service.VersionConflict):
            service.update_review_item(self.record.id, self.items[0].id,
                                       ReviewItemPatch(expected_version=1, checked=True))
        self.assertFalse(ReviewItem.objects.filter(checked=True).exists())

    def test_add_item_assigns_next_position_and_bumps_version(self):
        record, item = service.add_review_item(self.record.id, ReviewItemCreate(expected_version=1, text="核對數據"))
        self.assertEqual(item.position, 2)
        self.assertEqual(record.version, 2)
        service.delete_review_item(self.record.id, item.id, expected_version=2)
        record, item = service.add_review_item(self.record.id, ReviewItemCreate(expected_version=3, text="再加一項"))
        self.assertEqual(item.position, 2)

    def test_text_edit_resets_only_that_item(self):
        self.check(self.record, self.items[0])
        self.check(self.record, self.items[1])
        record, item = service.update_review_item(
            self.record.id, self.items[0].id, ReviewItemPatch(expected_version=1, text="改寫後的核查事項"))
        self.assertEqual(record.version, 2)
        self.assertFalse(item.checked)
        self.assertTrue(ReviewItem.objects.get(pk=self.items[1].pk).checked)

    def test_note_only_keeps_version_and_check(self):
        self.check(self.record, self.items[0])
        record, item = service.update_review_item(
            self.record.id, self.items[0].id, ReviewItemPatch(expected_version=1, note="已核對"))
        self.assertEqual(record.version, 1)
        self.assertTrue(item.checked)
        self.assertEqual(item.note, "已核對")

    def test_item_must_belong_to_record(self):
        _, other = self.confirm_polishing()
        with self.assertRaises(service.NotFound):
            service.update_review_item(other.id, self.items[0].id, ReviewItemPatch(expected_version=1, checked=True))
        with self.assertRaises(service.NotFound):
            service.delete_review_item(other.id, self.items[0].id, expected_version=1)

    def test_delete_item_bumps_version(self):
        record = service.delete_review_item(self.record.id, self.items[0].id, expected_version=1)
        self.assertEqual(record.version, 2)
        self.assertEqual(record.review_items.count(), 1)


class QueryAndProgressTests(ServiceTestCase):
    def test_progress_states_and_filters(self):
        batch = draft(self.project.id, activities=[
            activity(work_summary="無核查項", review_items=[]),
            activity(work_summary="未開始"),
            activity(work_summary="檢查中", matched_rule_ids=["test.polishing", "test.literature"],
                     review_items=[{"text": "a"}, {"text": "b"}, {"text": "c"}]),
            activity(work_summary="已完成", work_type="literature_review",
                     matched_rule_ids=["test.literature"], review_items=[{"text": "a"}]),
        ])
        records = {r.work_summary: r for r in service.confirm_draft(batch, confirmation(
            batch, *({"activity_id": a.id} for a in batch.activities)), CATALOG)}
        in_progress = records["檢查中"]
        self.check(in_progress, in_progress.review_items.all()[0])
        self.check(in_progress, in_progress.review_items.all()[1])
        done = records["已完成"]
        self.check(done, done.review_items.get())

        def summaries(**filters):
            return {r.work_summary for r in service.list_records(self.project.id, **filters)}

        expected = {"not_configured": {"無核查項"}, "pending": {"未開始"},
                    "in_progress": {"檢查中"}, "completed": {"已完成"}}
        for status, names in expected.items():
            self.assertEqual(summaries(review_status=status), names)
        self.assertEqual(summaries(review_status="unchecked"), {"無核查項", "未開始", "檢查中"})
        self.assertEqual(summaries(work_type="literature_review"), {"已完成"})
        self.assertEqual(summaries(search="檢查"), {"檢查中"})
        listed = {r.work_summary: r for r in service.list_records(self.project.id)}
        # Two cited rules must not double the review item count.
        progress = service.review_progress(listed["檢查中"])
        self.assertEqual((progress["checked"], progress["total"], progress["status"]), (2, 3, "in_progress"))
        data = service.serialize_record(listed["檢查中"])
        self.assertEqual(len(data["rules"]), 2)
        self.assertEqual(data["review_progress"]["total"], 3)
        with self.assertRaises(service.ValidationFailed):
            service.list_records(self.project.id, review_status="bogus")

    def test_list_unknown_project(self):
        with self.assertRaises(service.NotFound):
            service.list_records(uuid.uuid4())


class ExportTests(ServiceTestCase):
    def test_markdown_and_json_export(self):
        _, record = self.confirm_polishing(adoption_extent="partial", adopted_scope="第 2 節前兩段")
        self.check(record, record.review_items.all()[0])
        markdown = service.export_project(self.project.id, "markdown")
        self.assertIn("# 計算機倫理論文：AI 使用说明", markdown)
        self.assertIn("第 2 節前兩段（部分采用）", markdown)
        self.assertIn("已检查 1／2 项", markdown)
        self.assertIn("- [x] 逐項審閱修改", markdown)
        self.assertIn("## 待核查清单", markdown)
        self.assertIn("- [ ] 第 1 条", markdown)
        self.assertIn("測試條款 test.polishing（需標註），測試資料", markdown)
        data = json.loads(service.export_project(self.project.id, "json"))
        self.assertEqual(data["project"]["name"], "計算機倫理論文")
        self.assertEqual(data["records"][0]["review_progress"]["checked"], 1)
        with self.assertRaises(service.ValidationFailed):
            service.export_project(self.project.id, "pdf")

    def test_markdown_export_keeps_review_item_notes(self):
        _, record = self.confirm_polishing()
        item = record.review_items.all()[0]
        service.update_review_item(record.id, item.id, ReviewItemPatch(
            expected_version=1, note="第 3 段已改回原文"))
        self.check(record, item)
        markdown = service.export_project(self.project.id, "markdown")
        self.assertIn("第 3 段已改回原文", markdown)

    def test_empty_project_export(self):
        self.assertIn("目前没有已确认的使用记录", service.export_project(self.project.id))


class ConcurrencyTests(TransactionTestCase):
    """Real concurrent transactions; each thread uses its own connection."""

    def run_parallel(self, func, count=2):
        barrier = threading.Barrier(count)
        results = [None] * count

        def worker(index):
            try:
                barrier.wait()
                results[index] = func()
            except Exception as exc:  # collected for assertions
                results[index] = exc
            finally:
                connection.close()

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return results

    def setUp(self):
        self.project = Project.objects.create(name="並發測試")
        self.batch = draft(self.project.id)
        self.body = confirmation(self.batch, {"activity_id": self.batch.activities[1].id})

    def test_concurrent_edits_with_same_version_conflict(self):
        (record,) = service.confirm_draft(self.batch, self.body, CATALOG)
        results = self.run_parallel(lambda: service.update_record(
            record.id, RecordPatch(expected_version=1, adopted_scope=f"範圍 {uuid.uuid4()}"), CATALOG))
        conflicts = [r for r in results if isinstance(r, service.VersionConflict)]
        successes = [r for r in results if isinstance(r, UsageRecord)]
        self.assertEqual((len(successes), len(conflicts)), (1, 1), results)
        record.refresh_from_db()
        self.assertEqual(record.version, 2)

    def slow_locked_reads(self, delay=0.3):
        """Pause after each locked read so both transactions overlap.

        Without the row lock both requests would read version 1 during the
        pause and both would commit; with it the second waits and re-reads.
        """
        real = repository.get_record

        def slow(record_id, *, lock=False):
            record = real(record_id, lock=lock)
            if lock:
                time.sleep(delay)
            return record

        return mock.patch.object(repository, "get_record", side_effect=slow)

    def test_overlapping_edits_with_same_version_only_one_commits(self):
        (record,) = service.confirm_draft(self.batch, self.body, CATALOG)
        with self.slow_locked_reads():
            results = self.run_parallel(lambda: service.update_record(
                record.id, RecordPatch(expected_version=1, adopted_scope=f"範圍 {uuid.uuid4()}"), CATALOG))
        self.assertEqual(sorted(type(r).__name__ for r in results), ["UsageRecord", "VersionConflict"], results)
        record.refresh_from_db()
        self.assertEqual(record.version, 2)

    def test_overlapping_check_and_text_edit(self):
        (record,) = service.confirm_draft(self.batch, self.body, CATALOG)
        item = record.review_items.first()
        calls = iter([
            lambda: service.update_review_item(record.id, item.id, ReviewItemPatch(expected_version=1, text="新文字")),
            lambda: service.update_review_item(record.id, item.id, ReviewItemPatch(expected_version=1, checked=True)),
        ])
        lock = threading.Lock()

        def next_call():
            with lock:
                call = next(calls)
            return call()

        with self.slow_locked_reads():
            results = self.run_parallel(next_call)
        item.refresh_from_db()
        self.assertEqual(item.text, "新文字")
        # Either the check commits first (it does not bump the version) and
        # the text edit then resets it, or the edit commits first and the
        # stale check is refused. The new text is never left checked.
        self.assertFalse(item.checked, results)
        self.assertIsNone(item.checked_at)

    def test_concurrent_check_and_edit(self):
        (record,) = service.confirm_draft(self.batch, self.body, CATALOG)
        item = record.review_items.first()
        calls = iter([
            lambda: service.update_record(record.id, RecordPatch(expected_version=1, work_summary="新摘要"), CATALOG),
            lambda: service.update_review_item(record.id, item.id, ReviewItemPatch(expected_version=1, checked=True)),
        ])
        lock = threading.Lock()

        def next_call():
            with lock:
                call = next(calls)
            return call()

        results = self.run_parallel(next_call)
        record.refresh_from_db()
        item.refresh_from_db()
        # Either the edit commits first and the stale check is refused, or the
        # check commits first and the edit resets it. Both end unchecked.
        self.assertFalse(item.checked)
        self.assertEqual(record.version, 2)
        self.assertIsNone(item.checked_at)

    def test_concurrent_duplicate_confirmations_create_one_record(self):
        results = self.run_parallel(lambda: service.confirm_draft(self.batch, self.body, CATALOG), count=3)
        self.assertTrue(all(isinstance(r, list) for r in results), results)
        self.assertEqual({r[0].id for r in results}, {self.batch.activities[1].id})
        self.assertEqual(UsageRecord.objects.count(), 1)
        self.assertEqual(ReviewItem.objects.count(), 2)

    def test_concurrent_confirmations_listing_activities_in_different_order(self):
        first, second = self.batch.activities
        bodies = iter([
            confirmation(self.batch, {"activity_id": first.id}, {"activity_id": second.id}),
            confirmation(self.batch, {"activity_id": second.id}, {"activity_id": first.id}),
        ])
        lock = threading.Lock()

        def confirm():
            with lock:
                body = next(bodies)
            return service.confirm_draft(self.batch, body, CATALOG)

        with self.slow_locked_reads(0.2):
            results = self.run_parallel(confirm)
        self.assertTrue(all(isinstance(r, list) for r in results), results)
        # Each caller still gets records in the order it listed them.
        self.assertEqual({tuple(r.id for r in result) for result in results},
                         {(first.id, second.id), (second.id, first.id)})
        self.assertEqual(UsageRecord.objects.count(), 2)
