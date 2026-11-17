import uuid
from datetime import datetime, timezone

from django.test import SimpleTestCase
from pydantic import ValidationError

from apps import contracts
from apps.storage.models import Project, UsageRecord


def activity(**overrides):
    data = {
        "work_summary": "潤色論文第 2 節",
        "work_type": "text_polishing",
        "mapping_status": "matched",
        "matched_rule_ids": ["test.polishing"],
        "reason": "已有初稿，只修改語法和表達。",
        "suggested_scope": "論文第 2 節",
        "review_items": [{"text": "確認沒有改變原意"}],
    }
    data.update(overrides)
    return data


class EnumerationSyncTests(SimpleTestCase):
    def test_contract_values_match_django_choices(self):
        self.assertEqual(set(contracts.WORK_TYPES), set(UsageRecord.WorkType.values))
        self.assertEqual(set(contracts.MAPPING_STATUSES), set(UsageRecord.MappingStatus.values))
        self.assertEqual(set(contracts.ADOPTION_EXTENTS), set(UsageRecord.AdoptionExtent.values))
        self.assertEqual(set(contracts.PROJECT_TYPES), set(Project.Type.values))
        self.assertEqual(set(contracts.WORK_TYPE_LABELS), set(contracts.WORK_TYPES))


class AnalysisResultTests(SimpleTestCase):
    def test_compound_request_round_trip(self):
        result = contracts.AnalysisResult.model_validate({"activities": [
            activity(),
            activity(work_summary="整理文獻對比", work_type="literature_review",
                     matched_rule_ids=["test.literature", "test.literature"]),
        ]})
        self.assertEqual(len(result.activities), 2)
        self.assertEqual(result.activities[1].matched_rule_ids, ["test.literature"])

    def test_text_is_trimmed_and_string_review_items_accepted(self):
        result = contracts.AnalysisResult.model_validate({"activities": [
            activity(work_summary="  潤色  ", review_items=["  核對術語 "]),
        ]})
        self.assertEqual(result.activities[0].work_summary, "潤色")
        self.assertEqual(result.activities[0].review_items[0].text, "核對術語")

    def test_empty_activity_list_is_rejected(self):
        with self.assertRaises(ValidationError):
            contracts.AnalysisResult.model_validate({"activities": []})

    def test_unknown_work_type_is_rejected_with_location(self):
        with self.assertRaises(ValidationError) as ctx:
            contracts.AnalysisResult.model_validate({"activities": [activity(work_type="essay")]})
        self.assertEqual(ctx.exception.errors()[0]["loc"], ("activities", 0, "work_type"))

    def test_mapping_rules(self):
        cases = [
            activity(matched_rule_ids=[]),
            activity(reason="  "),
            activity(mapping_status="unmatched", matched_rule_ids=["test.polishing"]),
            activity(review_items=[{"text": "   "}]),
            activity(work_summary=" "),
        ]
        for data in cases:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                contracts.ActivityAnalysis.model_validate(data)
        ok = contracts.ActivityAnalysis.model_validate(
            activity(mapping_status="needs_context", matched_rule_ids=[], reason="",
                     questions=["論文是否已有初稿？"])
        )
        self.assertEqual(ok.questions, ["論文是否已有初稿？"])
        contracts.ActivityAnalysis.model_validate(
            activity(mapping_status="unmatched", matched_rule_ids=[], reason="指南沒有涉及")
        )


class ConfirmationTests(SimpleTestCase):
    def ids(self):
        return {"operation_id": str(uuid.uuid4()), "project_id": str(uuid.uuid4())}

    def test_partial_adoption_requires_scope(self):
        with self.assertRaises(ValidationError):
            contracts.Confirmation.model_validate({**self.ids(), "activities": [
                {"activity_id": str(uuid.uuid4()), "adoption_extent": "partial"},
            ]})
        with self.assertRaises(ValidationError):
            contracts.Confirmation.model_validate({**self.ids(), "activities": [
                {"activity_id": str(uuid.uuid4()), "adoption_extent": "partial", "adopted_scope": "  "},
            ]})
        ok = contracts.Confirmation.model_validate({**self.ids(), "activities": [
            {"activity_id": str(uuid.uuid4()), "adoption_extent": "partial",
             "adopted_scope": " 第 2 節前兩段 "},
        ]})
        self.assertEqual(ok.activities[0].adopted_scope, "第 2 節前兩段")

    def test_activity_confirmed_once_and_empty_selection_allowed(self):
        activity_id = str(uuid.uuid4())
        with self.assertRaises(ValidationError):
            contracts.Confirmation.model_validate({**self.ids(), "activities": [
                {"activity_id": activity_id}, {"activity_id": activity_id},
            ]})
        self.assertEqual(contracts.Confirmation.model_validate(self.ids()).activities, [])

    def test_unknown_fields_are_rejected(self):
        with self.assertRaises(ValidationError):
            contracts.Confirmation.model_validate({**self.ids(), "confirmed_at": "2026-01-01"})


class DraftBatchTests(SimpleTestCase):
    def test_activity_lookup(self):
        activity_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        batch = contracts.DraftBatch(
            operation_id=uuid.uuid4(), project_id=uuid.uuid4(), rule_set_id="test",
            rule_version="v1", occurred_at=now, created_at=now,
            activities=[contracts.Activity(id=activity_id, **activity())],
        )
        self.assertEqual(batch.activity(activity_id).work_type, "text_polishing")
        with self.assertRaises(KeyError):
            batch.activity(uuid.uuid4())


class EditContractTests(SimpleTestCase):
    def test_record_patch_requires_positive_version(self):
        with self.assertRaises(ValidationError):
            contracts.RecordPatch.model_validate({"expected_version": 0})
        patch = contracts.RecordPatch.model_validate({"expected_version": 2, "note": " x "})
        self.assertEqual(patch.model_dump(exclude_unset=True), {"expected_version": 2, "note": "x"})

    def test_review_patch_separates_text_and_check(self):
        with self.assertRaises(ValidationError):
            contracts.ReviewItemPatch.model_validate({"expected_version": 1, "text": "x", "checked": True})
        with self.assertRaises(ValidationError):
            contracts.ReviewItemPatch.model_validate({"expected_version": 1})
        contracts.ReviewItemPatch.model_validate({"expected_version": 1, "checked": True, "note": "ok"})

    def test_manual_record_mapping_rules(self):
        base = {"record_id": str(uuid.uuid4()), "operation_id": str(uuid.uuid4()),
                "project_id": str(uuid.uuid4()), "work_summary": "翻譯摘要", "adopted_scope": "摘要"}
        record = contracts.ManualRecordInput.model_validate(base)
        self.assertEqual(record.work_type, "unclassified")
        self.assertEqual(record.mapping_status, "needs_context")
        with self.assertRaises(ValidationError):
            contracts.ManualRecordInput.model_validate({**base, "mapping_status": "matched"})
