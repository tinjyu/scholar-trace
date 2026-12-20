import json
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.contracts import Confirmation
from apps.extraction import llm, service as extraction
from apps.importing import service
from apps.presentation import common
from apps.storage.models import ChatImport, ImportChunk, Project, UsageRecord


FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def output(ids=None):
    return json.dumps({"activities": [{
        "work_summary": "润色用户已完成的摘要", "work_type": "text_polishing", "mapping_status": "matched",
        "matched_rule_ids": ["test.polishing"], "reason": "用户已有初稿，AI 修改表达。",
        "suggested_scope": "摘要", "source_message_ids": ids or ["m1", "m2"],
        "review_items": [{"text": "对照原文确认未改变原意。"}], "questions": [],
    }]}, ensure_ascii=False)


@override_settings(SCHOLAR_TRACE_RULES_DIR=FIXTURES / "rules")
class ChatImportWorkflowTests(TransactionTestCase):
    def setUp(self):
        self.project = Project.objects.create(name="导入测试", project_type="paper")
        payload = {"title": "摘要讨论", "model": "original-chat-model", "messages": [
            {"role": "user", "content": "请润色我写好的摘要", "timestamp": "2026-10-01T10:00:00+08:00"},
            {"role": "assistant", "content": "建议修改版本"}]}
        self.content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.batch, _ = service.create_import(self.project, "conversation.json", self.content)
        self.url = f"/ui/projects/{self.project.id}/imports/{self.batch.id}/"

    def analyse(self, response=None):
        ImportChunk.objects.filter(conversation__batch=self.batch).update(status=ImportChunk.Status.QUEUED)
        client = mock.Mock(model="gpt-analysis-model")
        client.complete.return_value = response or output()
        service.process_import(self.batch.id, client=client)
        return ImportChunk.objects.get(conversation__batch=self.batch), client

    def test_upload_preview_and_duplicate_do_not_call_model_or_create_records(self):
        with mock.patch("apps.extraction.llm.LLMClient") as model:
            uploaded = SimpleUploadedFile("same.json", self.content, content_type="application/json")
            response = self.client.post(f"/ui/projects/{self.project.id}/import/", {"transcript": uploaded})
            self.assertRedirects(response, self.url + "?duplicate=1")
            model.assert_not_called()
        self.assertEqual(ChatImport.objects.count(), 1)
        self.assertEqual(UsageRecord.objects.count(), 0)
        self.assertContains(self.client.get(self.url), "建议修改版本")

    def test_analysis_survives_memory_reset_then_bulk_confirm_is_idempotent(self):
        chunk, client = self.analyse()
        self.assertEqual(chunk.status, "done", chunk.error)
        self.assertEqual(chunk.analysis_model, "gpt-analysis-model")
        self.assertEqual(UsageRecord.objects.count(), 0)
        extraction.store.clear()
        draft = common.require_draft(chunk.operation_id)
        self.assertEqual(draft.model_name, "original-chat-model")
        aid = str(draft.activities[0].id)
        page = self.client.get(self.url)
        self.assertContains(page, aid)
        self.assertContains(page, "m1, m2")
        self.assertContains(page, "setTimeout(poll, 2500)", count=0)
        response = self.client.post(self.url, {"action": "confirm", "activity_ids": [aid],
                                              f"scope_{aid}": "摘要", f"extent_{aid}": "full"})
        self.assertEqual(response.status_code, 200)
        record = UsageRecord.objects.get()
        self.assertEqual(record.source, "import")
        self.assertEqual(record.import_chunk_id, chunk.id)
        self.assertEqual(record.source_message_ids, ["m1", "m2"])
        self.assertEqual(record.model_name, "original-chat-model")
        self.assertEqual(timezone.localtime(record.occurred_at).date().isoformat(), "2026-10-01")
        self.assertFalse(record.review_items.get().checked)
        self.assertContains(self.client.get(f"/ui/records/{record.id}/"), "原始聊天来源")
        confirmation = Confirmation(project_id=self.project.id, operation_id=chunk.operation_id,
                                    activities=[{"activity_id": aid, "adopted_scope": "摘要"}])
        common.confirm(confirmation)
        self.assertEqual(UsageRecord.objects.count(), 1)
        extraction.store.clear()
        self.assertEqual(common.require_draft(chunk.operation_id).confirmed_record_ids, [record.id])

    def test_unanswered_requests_do_not_become_ai_work(self):
        chunk = ImportChunk.objects.get(conversation__batch=self.batch)
        chunk.messages = [chunk.messages[0]]
        chunk.status = ImportChunk.Status.QUEUED
        chunk.save()
        client = mock.Mock(model="test")
        service.process_import(self.batch.id, client=client)
        client.complete.assert_not_called()
        chunk.refresh_from_db()
        self.assertEqual(chunk.status, "skipped")
        self.assertEqual(chunk.analysis_model, "")
        self.assertEqual(chunk.draft_data, {})
        page = self.client.get(self.url)
        self.assertContains(page, "已跳过")
        self.assertContains(page, "未调用模型")
        self.assertNotContains(page, "本段分析模型")
        self.assertNotContains(page, "分析完成")
        self.assertNotContains(page, "本段未识别到")
        state = self.client.get(self.url + "status").json()
        self.assertEqual((state["done"], state["skipped"]), (0, 1))

    def test_configuration_error_pauses_queue_and_retry_skips_finished_work(self):
        # A long conversation starts with a user-only segment, then eight AI replies.
        first = ImportChunk.objects.get(conversation__batch=self.batch)
        replies = [ImportChunk(conversation=first.conversation, position=i, messages=first.messages)
                   for i in range(1, 9)]
        ImportChunk.objects.bulk_create(replies)
        first.messages = first.messages[:1]
        first.save()
        chunks = first.conversation.chunks.all()
        chunks.update(status="queued")
        other, _ = service.create_import(self.project, "other.json", self.content, context="other")
        outside = ImportChunk.objects.get(conversation__batch=other)
        outside.status = "queued"
        outside.save()

        client = mock.Mock(model="unavailable")
        client.complete.side_effect = llm.LLMConfigurationError("请检查 SCHOLAR_TRACE_LLM_MODEL")
        service.process_import(self.batch.id, client=client)
        client.complete.assert_called_once()
        self.assertEqual(list(chunks.values_list("status", flat=True)), ["skipped", "failed"] + ["paused"] * 7)
        self.assertFalse(chunks.filter(status="paused").exclude(attempts=0).exists())
        outside.refresh_from_db()
        self.assertEqual(outside.status, "queued")
        state = self.client.get(self.url + "status").json()
        self.assertFalse(state["active"])
        self.assertEqual((state["done"], state["skipped"], state["failed"], state["paused"]), (0, 1, 1, 7))
        page = self.client.get(self.url)
        self.assertContains(page, "SCHOLAR_TRACE_LLM_MODEL")
        self.assertContains(page, "继续分析／重试失败段")
        self.assertContains(page, "无需重新上传")

        with mock.patch.object(llm.LLMConfig, "from_env"), mock.patch.object(service.subprocess, "Popen") as spawn:
            self.client.post(self.url, {"action": "start", "conversation_ids": [str(first.conversation_id)]})
            spawn.assert_called_once()
        fixed = mock.Mock(model="deepseek-flash")
        fixed.complete.return_value = '{"activities": []}'
        service.process_import(self.batch.id, client=fixed)
        self.assertEqual(fixed.complete.call_count, 8)
        self.assertEqual(chunks.filter(status="done", analysis_model="deepseek-flash", error="").count(), 8)
        self.assertEqual(chunks.get(position=0).status, "skipped")
        self.assertEqual(chunks.get(position=1).attempts, 2)
        self.assertEqual(chunks.get(position=2).attempts, 1)

    def test_stale_configuration_failure_cannot_pause_a_new_run(self):
        first = ImportChunk.objects.get(conversation__batch=self.batch)
        second = ImportChunk.objects.create(conversation=first.conversation, position=1, messages=first.messages)
        first.conversation.chunks.update(status="queued")

        def fail_late(claimed, **kwargs):
            ImportChunk.objects.filter(pk=claimed.pk).update(started_at=claimed.started_at + timedelta(seconds=1))
            raise llm.LLMConfigurationError("late error")

        with mock.patch.object(service, "analyse_chunk", side_effect=fail_late):
            service.process_import(self.batch.id)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.status, second.status), ("running", "queued"))

    def test_hallucinated_sources_fail_and_retry_does_not_touch_completed_chunks(self):
        chunk, client = self.analyse(output(["invented-message"]))
        self.assertEqual(chunk.status, "failed")
        self.assertIn("来源消息", chunk.error)
        self.assertEqual(client.complete.call_count, 2)
        with mock.patch.object(service.llm.LLMConfig, "from_env"), mock.patch.object(service.subprocess, "Popen") as spawn:
            self.assertTrue(service.start_import(self.batch.id))
            spawn.assert_called_once()
        good = mock.Mock(model="test")
        good.complete.return_value = output()
        service.process_import(self.batch.id, client=good)
        with mock.patch.object(service.llm.LLMConfig, "from_env"), mock.patch.object(service.subprocess, "Popen") as spawn:
            self.assertFalse(service.start_import(self.batch.id))
            spawn.assert_not_called()

    def test_nonacademic_chat_can_finish_without_candidates(self):
        chunk, client = self.analyse('{"activities": []}')
        client.complete.assert_called_once()
        self.assertEqual(chunk.status, "done", chunk.error)
        self.assertEqual(chunk.analysis_model, client.model)
        self.assertEqual(chunk.draft_data, {})
        self.assertContains(self.client.get(self.url), "本段未识别到需要记录的学术 AI 工作")

    def test_ignore_does_not_create_records_and_cross_import_selection_is_rejected(self):
        chunk, _ = self.analyse()
        aid = chunk.draft_data["activities"][0]["id"]
        self.client.post(self.url, {"action": "ignore", "activity_ids": [aid]})
        chunk.refresh_from_db()
        self.assertIn(aid, chunk.ignored_activity_ids)
        self.assertEqual(UsageRecord.objects.count(), 0)
        page = self.client.post(self.url, {"action": "confirm", "activity_ids": [str(self.project.id)]})
        self.assertContains(page, "不属于这次导入")

    def test_stale_running_tasks_can_be_recovered(self):
        ImportChunk.objects.filter(conversation__batch=self.batch).update(
            status="running", started_at=timezone.now() - timedelta(minutes=20))
        self.assertEqual(service.recover_interrupted(self.batch.id), 1)
        chunk = ImportChunk.objects.get(conversation__batch=self.batch)
        self.assertEqual(chunk.status, "failed")

    def test_source_page_escapes_html_and_invalid_upload_is_readable(self):
        uploaded = SimpleUploadedFile("chat.txt", b'User: <script>alert(1)</script>\nAssistant: reply')
        response = self.client.post(f"/ui/projects/{self.project.id}/import/", {"transcript": uploaded})
        page = self.client.get(response.url)
        self.assertContains(page, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(page, "<script>alert(1)</script>")
        page = self.client.post(f"/ui/projects/{self.project.id}/import/", {})
        self.assertContains(page, "请选择聊天工具导出的文件")

    def test_start_page_uses_background_worker_and_polls_progress(self):
        conversation = self.batch.conversations.get()
        with mock.patch.object(service.llm.LLMConfig, "from_env"), mock.patch.object(service.subprocess, "Popen") as spawn:
            response = self.client.post(self.url, {"action": "start", "conversation_ids": [str(conversation.id)]})
            self.assertRedirects(response, self.url)
            self.client.post(self.url, {"action": "start", "conversation_ids": [str(conversation.id)]})
            spawn.assert_called_once()
        self.assertContains(self.client.get(self.url), "setTimeout(poll, 2500)")
        self.assertTrue(self.client.get(self.url + "status").json()["active"])

    def test_source_link_finds_chunk_on_later_page(self):
        original = ImportChunk.objects.get(conversation__batch=self.batch)
        for position in range(1, 10):
            last = ImportChunk.objects.create(conversation=original.conversation, position=position,
                                              messages=original.messages)
        page = self.client.get(self.url, {"chunk": str(last.id)})
        self.assertEqual(page.context["pagination"].number, 2)
        self.assertContains(page, f'id="chunk-{last.id}"')

    def test_import_api_rejects_unknown_activity_and_exports_sources(self):
        chunk, _ = self.analyse()
        body = {"operation_id": str(chunk.operation_id), "project_id": str(self.project.id),
                "activities": [{"activity_id": str(self.project.id), "adopted_scope": "摘要"}]}
        response = self.client.post("/records/confirm", json.dumps(body), content_type="application/json")
        self.assertEqual(response.status_code, 400)
        body["activities"][0]["activity_id"] = chunk.draft_data["activities"][0]["id"]
        response = self.client.post("/records/confirm", json.dumps(body), content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content)
        record = response.json()["records"][0]
        self.assertEqual(record["import_source"]["message_ids"], ["m1", "m2"])
        self.assertEqual(record["import_source"]["analysis_model"], "gpt-analysis-model")
        exported = self.client.get(f"/projects/{self.project.id}/export?format=markdown")
        self.assertIn("聊天记录导入", exported.content.decode())

    def test_failure_in_one_chunk_does_not_stop_the_next(self):
        first = ImportChunk.objects.get(conversation__batch=self.batch)
        second = ImportChunk.objects.create(conversation=first.conversation, position=1, messages=first.messages)
        ImportChunk.objects.filter(conversation__batch=self.batch).update(status="queued")
        client = mock.Mock(model="test")
        client.complete.side_effect = [RuntimeError("temporary failure"), output()]
        service.process_import(self.batch.id, client=client)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, "failed")
        self.assertEqual(second.status, "done", second.error)

    def test_old_queued_work_is_not_interrupted_while_batch_is_making_progress(self):
        first = ImportChunk.objects.get(conversation__batch=self.batch)
        first.status = "done"
        first.save()
        second = ImportChunk.objects.create(conversation=first.conversation, position=1, status="queued")
        ImportChunk.objects.filter(pk=second.id).update(updated_at=timezone.now() - timedelta(minutes=20))
        self.assertEqual(service.recover_interrupted(self.batch.id), 0)
        second.refresh_from_db()
        self.assertEqual(second.status, "queued")

    def test_late_worker_result_cannot_overwrite_a_task_already_marked_interrupted(self):
        chunk = ImportChunk.objects.get(conversation__batch=self.batch)
        chunk.status = "queued"
        chunk.save()

        def finish_after_interruption(claimed, **kwargs):
            ImportChunk.objects.filter(pk=claimed.id).update(status="failed", error="interrupted")
            return {}, "test"

        with mock.patch.object(service, "analyse_chunk", side_effect=finish_after_interruption):
            service.process_import(self.batch.id, client=mock.Mock())
        chunk.refresh_from_db()
        self.assertEqual(chunk.status, "failed")
        self.assertEqual(chunk.error, "interrupted")

    def test_claiming_old_queued_work_keeps_remaining_queue_alive(self):
        first = ImportChunk.objects.get(conversation__batch=self.batch)
        ImportChunk.objects.create(conversation=first.conversation, position=1, messages=first.messages)
        ImportChunk.objects.filter(conversation__batch=self.batch).update(
            status="queued", updated_at=timezone.now() - timedelta(minutes=20))

        def progress_check(claimed, **kwargs):
            self.assertEqual(service.recover_interrupted(self.batch.id), 0)
            return {}, "test"

        with mock.patch.object(service, "analyse_chunk", side_effect=progress_check):
            service.process_import(self.batch.id, client=mock.Mock())
        self.assertEqual(ImportChunk.objects.filter(conversation__batch=self.batch, status="done").count(), 2)
