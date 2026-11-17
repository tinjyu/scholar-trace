"""JSON interface and HTML page tests. The LLM is replaced by fixed output."""

import json
import uuid
from pathlib import Path
from unittest import mock

from django.test import TestCase, override_settings

from apps.extraction import service as extraction
from apps.storage.models import Project, ReviewItem, UsageRecord

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
COMPOUND = json.loads((FIXTURES / "analysis" / "compound.json").read_text(encoding="utf-8"))


@override_settings(SCHOLAR_TRACE_RULES_DIR=FIXTURES / "rules")
class ViewTestCase(TestCase):
    def setUp(self):
        extraction.store.clear()
        self.project = Project.objects.create(name="計算機倫理論文", project_type="paper",
                                              requirements="禁止 AI 撰寫結論")

    def tearDown(self):
        extraction.store.clear()

    def send(self, method, path, body=None):
        return getattr(self.client, method)(path, data=json.dumps(body or {}),
                                            content_type="application/json")

    def submit_draft(self, analysis=None):
        response = self.send("post", "/drafts", {"project_id": str(self.project.id),
                                                 "analysis": analysis or COMPOUND,
                                                 "agent_name": "codex", "request_text": "整理文獻並潤色"})
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def confirm_polishing(self, **choice):
        draft = self.submit_draft()
        polishing = draft["activities"][1]["id"]
        response = self.send("post", "/records/confirm", {
            "operation_id": draft["operation_id"], "project_id": str(self.project.id),
            "activities": [{"activity_id": polishing, **choice}]})
        self.assertEqual(response.status_code, 201, response.content)
        return draft, response.json()["records"][0]


class ApiTests(ViewTestCase):
    def test_project_create_list_and_prompt(self):
        response = self.send("post", "/projects", {"name": "新項目", "project_type": "thesis"})
        self.assertEqual(response.status_code, 201)
        names = [p["name"] for p in self.client.get("/projects").json()["projects"]]
        self.assertIn("新項目", names)
        self.assertEqual(self.send("post", "/projects", {"name": " "}).status_code, 400)
        prompt = self.client.get(f"/projects/{self.project.id}/analysis-prompt").json()
        self.assertEqual(prompt["rule_version"], "test-2026")
        self.assertIn("test.polishing", prompt["instructions"])
        self.assertIn("禁止 AI 撰寫結論", prompt["instructions"])

    def test_write_requests_require_json(self):
        response = self.client.post("/projects", {"name": "x"})
        self.assertEqual(response.status_code, 415)
        response = self.client.post("/projects", data="{bad", content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.put("/projects").status_code, 405)

    def test_draft_submit_and_read(self):
        draft = self.submit_draft()
        self.assertEqual(len(draft["activities"]), 2)
        self.assertTrue(draft["confirm_url"].endswith(f"/ui/drafts/{draft['operation_id']}/"))
        self.assertIn("ScholarTrace 已分析 2 项", draft["summary"])
        again = self.client.get(f"/drafts/{draft['operation_id']}").json()
        self.assertEqual(again["activities"][1]["rules"][0]["rule_id"], "test.polishing")
        self.assertEqual(self.client.get(f"/drafts/{uuid.uuid4()}").status_code, 404)
        self.assertEqual(UsageRecord.objects.count(), 0)  # drafts are not records

    def test_draft_validation_errors_are_field_level(self):
        bad = json.loads(json.dumps(COMPOUND))
        bad["activities"][0]["matched_rule_ids"] = ["made.up"]
        response = self.send("post", "/drafts", {"project_id": str(self.project.id), "analysis": bad})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["errors"][0]["loc"], ["activities", 0, "matched_rule_ids", 0])
        noisy = (FIXTURES / "analysis" / "noisy_output.txt").read_text(encoding="utf-8")
        response = self.send("post", "/drafts", {"project_id": str(self.project.id), "analysis": noisy})
        self.assertEqual(response.status_code, 201)
        response = self.send("post", "/drafts", {"project_id": str(uuid.uuid4()), "analysis": COMPOUND})
        self.assertEqual(response.status_code, 404)

    def test_analyze_uses_llm_stand_in(self):
        with mock.patch("apps.extraction.llm.LLMClient") as client_cls:
            client_cls.return_value.complete.return_value = json.dumps(COMPOUND, ensure_ascii=False)
            client_cls.return_value.model = "fake-model"
            response = self.send("post", "/drafts/analyze", {
                "project_id": str(self.project.id), "request": "整理文獻並潤色第 2 節", "context": "已有初稿"})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["model_name"], "fake-model")
        self.assertEqual(self.send("post", "/drafts/analyze", {"project_id": str(self.project.id)}).status_code, 400)

    def test_analyze_without_configuration(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            response = self.send("post", "/drafts/analyze", {"project_id": str(self.project.id), "request": "x"})
        self.assertEqual(response.status_code, 503)

    def test_confirm_partial_and_retry(self):
        draft = self.submit_draft()
        body = {"operation_id": draft["operation_id"], "project_id": str(self.project.id),
                "activities": [{"activity_id": draft["activities"][1]["id"],
                                "adoption_extent": "partial", "adopted_scope": "第 2 節前兩段"}]}
        first = self.send("post", "/records/confirm", body)
        self.assertEqual(first.status_code, 201)
        record = first.json()["records"][0]
        self.assertEqual(record["adopted_scope"], "第 2 節前兩段")
        self.assertEqual(record["review_progress"]["status"], "pending")
        second = self.send("post", "/records/confirm", body)
        self.assertEqual(second.json()["records"][0]["id"], record["id"])
        self.assertEqual(UsageRecord.objects.count(), 1)
        body["activities"][0]["adopted_scope"] = "第 2 節全部"
        self.assertEqual(self.send("post", "/records/confirm", body).status_code, 409)
        body["activities"][0].pop("adopted_scope")
        self.assertEqual(self.send("post", "/records/confirm", body).status_code, 400)
        self.assertEqual(self.client.get(f"/drafts/{draft['operation_id']}").json()["status"], "confirmed")

    def test_records_query_patch_review_and_delete(self):
        _, record = self.confirm_polishing()
        rid = record["id"]
        listed = self.client.get(f"/projects/{self.project.id}/records?review_status=unchecked").json()
        self.assertEqual(listed["count"], 1)
        self.assertEqual(self.client.get(
            f"/projects/{self.project.id}/records?work_type=translation").json()["count"], 0)
        self.assertEqual(self.client.get(
            f"/projects/{self.project.id}/records?review_status=bogus").status_code, 400)

        item = record["review_items"][0]["id"]
        url = f"/records/{rid}/review-items/{item}"
        checked = self.send("patch", url, {"expected_version": 1, "checked": True}).json()
        self.assertTrue(checked["item"]["checked"])
        self.assertEqual(checked["record"]["review_progress"]["checked"], 1)
        self.assertEqual(self.send("patch", url, {"expected_version": 1, "text": "x", "checked": True}).status_code, 400)

        patched = self.send("patch", f"/records/{rid}", {"expected_version": 1, "adopted_scope": "第一段"})
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["record"]["version"], 2)
        self.assertEqual(patched.json()["record"]["review_progress"]["checked"], 0)
        stale = self.send("patch", url, {"expected_version": 1, "checked": True})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["current_version"], 2)

        added = self.send("post", f"/records/{rid}/review-items", {"expected_version": 2, "text": "核對數據"})
        self.assertEqual(added.status_code, 201)
        new_item = added.json()["item"]["id"]
        deleted = self.send("delete", f"/records/{rid}/review-items/{new_item}", {"expected_version": 3})
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.delete(f"/records/{rid}/review-items/{item}").status_code, 400)
        other = self.send("patch", f"/records/{uuid.uuid4()}/review-items/{item}", {"expected_version": 1, "checked": True})
        self.assertEqual(other.status_code, 404)

        self.assertEqual(self.client.get(f"/records/{rid}").json()["record"]["version"], 4)
        self.assertEqual(self.client.delete(f"/records/{rid}?expected_version=1").status_code, 409)
        self.assertEqual(self.client.delete(f"/records/{rid}?expected_version=4").status_code, 204)
        self.assertEqual(self.client.get(f"/records/{rid}").status_code, 404)

    def test_manual_record(self):
        body = {"record_id": str(uuid.uuid4()), "operation_id": str(uuid.uuid4()),
                "project_id": str(self.project.id), "work_summary": "翻譯摘要", "work_type": "translation",
                "adopted_scope": "英文摘要", "occurred_at": "2026-10-01T08:00:00+08:00"}
        response = self.send("post", "/records/manual", body)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["record"]["source"], "manual")
        self.assertEqual(self.send("post", "/records/manual", body).status_code, 201)
        self.assertEqual(UsageRecord.objects.count(), 1)
        body.pop("adopted_scope")
        self.assertEqual(self.send("post", "/records/manual", body).status_code, 400)

    def test_export(self):
        self.confirm_polishing(adoption_extent="partial", adopted_scope="前兩段")
        md = self.client.get(f"/projects/{self.project.id}/export?format=markdown")
        self.assertEqual(md.status_code, 200)
        self.assertIn("text/markdown", md["Content-Type"])
        self.assertIn("前兩段（部分采用）", md.content.decode())
        js = self.client.get(f"/projects/{self.project.id}/export?format=json&download=1")
        self.assertIn("attachment", js["Content-Disposition"])
        self.assertEqual(len(json.loads(js.content)["records"]), 1)
        self.assertEqual(self.client.get(f"/projects/{self.project.id}/export?format=pdf").status_code, 400)


class PageTests(ViewTestCase):
    def test_project_list_and_create(self):
        self.assertRedirects(self.client.get("/"), "/ui/projects/")
        page = self.client.get("/ui/projects/")
        self.assertContains(page, "计算机伦理论文")
        self.assertContains(page, "新建项目")
        response = self.client.post("/ui/projects/", {"name": "大作業", "project_type": "coursework"})
        project = Project.objects.get(name="大作業")
        self.assertRedirects(response, f"/ui/projects/{project.id}/?msg=project_created")
        self.assertContains(self.client.post("/ui/projects/", {"name": " "}), "name")

    def test_project_page_filters_and_pending_drafts(self):
        draft = self.submit_draft()
        page = self.client.get(f"/ui/projects/{self.project.id}/")
        self.assertContains(page, "待确认的分析")
        self.assertContains(page, draft["operation_id"])
        self.confirm_polishing()
        page = self.client.get(f"/ui/projects/{self.project.id}/?review_status=unchecked")
        self.assertContains(page, "已检查 0／2 项")
        page = self.client.get(f"/ui/projects/{self.project.id}/?review_status=completed")
        self.assertContains(page, "没有符合条件的记录")
        self.assertEqual(self.client.get(f"/ui/projects/{uuid.uuid4()}/").status_code, 404)

    def test_project_page_shows_next_step(self):
        page = self.client.get(f"/ui/projects/{self.project.id}/")
        self.assertContains(page, "第一步：分析一次 AI 请求")
        _, data = self.confirm_polishing()
        page = self.client.get(f"/ui/projects/{self.project.id}/")
        self.assertContains(page, "还有 1 条记录没核查完")
        self.assertContains(page, f'data-href="/ui/records/{data["id"]}/"')
        self.assertContains(self.client.get("/ui/projects/"), "1 条待核查")

    def test_export_page(self):
        url = f"/ui/projects/{self.project.id}/export/"
        self.assertContains(self.client.get(url), "还没有使用记录")
        _, data = self.confirm_polishing()
        page = self.client.get(url)
        self.assertContains(page, "还有 1 条记录没核查完")
        self.assertContains(page, "AI 使用说明")
        self.assertContains(page, "format=markdown&amp;download=1")
        self.assertContains(page, "format=json&amp;download=1")
        for item in data["review_items"]:
            version = self.client.get(f"/records/{data['id']}").json()["record"]["version"]
            self.send("patch", f"/records/{data['id']}/review-items/{item['id']}",
                      {"expected_version": version, "checked": True})
        self.assertContains(self.client.get(url), "条记录都已核查完")
        self.assertEqual(self.client.get(f"/ui/projects/{uuid.uuid4()}/export/").status_code, 404)

    def test_confirm_panel_partial_adoption(self):
        draft = self.submit_draft()
        literature, polishing = (a["id"] for a in draft["activities"])
        url = f"/ui/drafts/{draft['operation_id']}/"
        page = self.client.get(url)
        self.assertContains(page, "确认本次分析")
        self.assertContains(page, "语言润色")
        form = {
            f"adopt_{polishing}": "on", f"summary_{polishing}": "潤色第 2 節",
            f"work_type_{polishing}": "text_polishing", f"mapping_{polishing}": "matched",
            f"rules_{polishing}": ["test.polishing"], f"reason_{polishing}": "已有初稿",
            f"extent_{polishing}": "partial", f"scope_{polishing}": "論文第 2 節",
            f"review_{polishing}": "確認原意\n核對術語\n", f"note_{polishing}": "",
            f"summary_{literature}": "整理文獻", f"extent_{literature}": "full",
        }
        # Partial adoption with the unchanged suggested scope is refused.
        self.assertContains(self.client.post(url, form), "部分采用")
        self.assertEqual(UsageRecord.objects.count(), 0)
        form[f"scope_{polishing}"] = "第 2 節前兩段"
        response = self.client.post(url, form)
        self.assertRedirects(response, f"/ui/projects/{self.project.id}/?msg=confirmed")
        record = UsageRecord.objects.get()
        self.assertEqual((record.adoption_extent, record.adopted_scope), ("partial", "第 2 節前兩段"))
        self.assertEqual(list(record.review_items.values_list("text", flat=True)), ["確認原意", "核對術語"])
        self.assertContains(self.client.get(url), "此分析已保存 1 条记录")

    def test_confirm_panel_shows_service_errors(self):
        draft = self.submit_draft()
        polishing = draft["activities"][1]["id"]
        url = f"/ui/drafts/{draft['operation_id']}/"
        response = self.client.post(url, {
            f"adopt_{polishing}": "on", f"summary_{polishing}": "潤色", f"work_type_{polishing}": "text_polishing",
            f"mapping_{polishing}": "matched", f"reason_{polishing}": "x", f"extent_{polishing}": "full",
            f"scope_{polishing}": "第 2 節"})
        self.assertContains(response, "第 1 项工作：匹配状态为「已匹配条款」时，请至少选择一个条款")
        self.assertNotContains(response, "matched activities")
        self.assertEqual(self.client.get(f"/ui/drafts/{uuid.uuid4()}/").status_code, 404)

    def test_confirm_without_rules_reports_chinese_errors(self):
        draft = self.submit_draft()
        polishing = draft["activities"][1]["id"]
        # Page: the form posts no rules for a matched activity.
        page = self.client.post(f"/ui/drafts/{draft['operation_id']}/", {
            f"adopt_{polishing}": "on", f"summary_{polishing}": "潤色", f"work_type_{polishing}": "text_polishing",
            f"mapping_{polishing}": "matched", f"reason_{polishing}": "已有初稿", f"extent_{polishing}": "full",
            f"scope_{polishing}": "第 2 節"})
        self.assertContains(page, "匹配状态与条款不一致")
        self.assertContains(page, "请至少选择一个条款")
        # API: same confirmation with an empty rule list.
        response = self.send("post", "/records/confirm", {
            "operation_id": draft["operation_id"], "project_id": str(self.project.id),
            "activities": [{"activity_id": polishing, "mapping_status": "matched", "matched_rule_ids": []}]})
        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertEqual(set(body), {"error", "message", "errors"})
        self.assertEqual(body["errors"], [{"loc": ["activities", 0],
                                           "msg": "匹配状态为「已匹配条款」时，请至少选择一个条款"}])
        # API: pydantic errors use Chinese templates and keep loc.
        response = self.send("post", "/records/confirm", {
            "operation_id": "not-a-uuid", "activities": [{"activity_id": polishing, "work_type": "essay"}]})
        errors = {tuple(e["loc"]): e["msg"] for e in response.json()["errors"]}
        self.assertEqual(errors[("operation_id",)], "编号格式无效")
        self.assertEqual(errors[("project_id",)], "此项为必填")
        self.assertIn("取值无效，应为以下之一：literature_review、", errors[("activities", 0, "work_type")])
        self.assertEqual(UsageRecord.objects.count(), 0)

    def test_analyze_page(self):
        self.assertContains(self.client.get(f"/ui/projects/{self.project.id}/analyze/"), "开始分析")
        with mock.patch("apps.extraction.llm.LLMClient") as client_cls:
            client_cls.return_value.complete.return_value = json.dumps(COMPOUND, ensure_ascii=False)
            client_cls.return_value.model = "fake-model"
            response = self.client.post(f"/ui/projects/{self.project.id}/analyze/", {"request": "潤色", "context": ""})
        draft = extraction.store.for_project(self.project.id)[0]
        self.assertRedirects(response, f"/ui/drafts/{draft.operation_id}/")
        self.assertContains(self.client.post(f"/ui/projects/{self.project.id}/analyze/", {"request": ""}),
                            "请填写用户给 AI 的请求")

    def test_manual_page_retry_safe(self):
        page = self.client.get(f"/ui/projects/{self.project.id}/manual/")
        record_id = page.context["values"]["record_id"]
        form = {"record_id": record_id, "operation_id": page.context["values"]["operation_id"],
                "work_summary": "翻譯摘要", "work_type": "translation", "mapping_status": "matched",
                "rule_ids": ["test.polishing"], "reason": "翻譯已有內容", "adopted_scope": "英文摘要",
                "adoption_extent": "full", "occurred_at": "2026-10-01T08:00", "review_text": "核對術語"}
        response = self.client.post(f"/ui/projects/{self.project.id}/manual/", form)
        self.assertRedirects(response, f"/ui/records/{record_id}/?msg=manual_saved")
        self.client.post(f"/ui/projects/{self.project.id}/manual/", form)
        self.assertEqual(UsageRecord.objects.count(), 1)
        record = UsageRecord.objects.get()
        self.assertEqual(record.source, "manual")
        self.assertEqual(record.occurred_at.isoformat(), "2026-10-01T00:00:00+00:00")
        form["adopted_scope"] = ""
        page = self.client.post(f"/ui/projects/{self.project.id}/manual/", form)
        self.assertContains(page, "实际采用范围：不能为空")
        self.assertNotContains(page, "Value error")

    def test_record_page_review_edit_and_delete(self):
        _, data = self.confirm_polishing()
        url = f"/ui/records/{data['id']}/"
        page = self.client.get(url)
        self.assertContains(page, "已检查 0／2 项")
        self.assertContains(page, "测试第 2 条")
        item = data["review_items"][0]["id"]
        self.send("patch", f"/records/{data['id']}/review-items/{item}", {"expected_version": 1, "checked": True})
        self.assertContains(self.client.get(url), "已检查 1／2 项")

        # Saving the edit form unchanged keeps the version and the checks.
        record = UsageRecord.objects.get()
        edit = {"action": "edit", "expected_version": 1, "work_summary": record.work_summary,
                "work_type": record.work_type, "mapping_status": record.mapping_status,
                "rule_ids": ["test.polishing"], "reason": record.reason,
                "adopted_scope": record.adopted_scope, "adoption_extent": "full",
                "occurred_at": page.context["occurred_input"], "note": ""}
        self.assertRedirects(self.client.post(url, edit), f"{url}?msg=record_saved")
        record.refresh_from_db()
        self.assertEqual(record.version, 1)
        self.assertTrue(ReviewItem.objects.filter(checked=True).exists())

        edit["adopted_scope"] = "第一段"
        self.client.post(url, edit)
        record.refresh_from_db()
        self.assertEqual(record.version, 2)
        self.assertFalse(ReviewItem.objects.filter(checked=True).exists())
        self.assertContains(self.client.post(url, edit), "记录已被修改")  # stale version

        self.client.post(url, {"action": "add_item", "expected_version": 2, "text": "核對數據"})
        self.assertEqual(record.review_items.count(), 3)
        new_item = record.review_items.get(text="核對數據")
        self.client.post(url, {"action": "edit_item", "expected_version": 3, "item_id": new_item.id,
                               "text": "核對所有數據", "note": "重要"})
        new_item.refresh_from_db()
        self.assertEqual((new_item.text, new_item.note), ("核對所有數據", "重要"))
        self.client.post(url, {"action": "delete_item", "expected_version": 4, "item_id": new_item.id})
        self.assertEqual(record.review_items.count(), 2)

        response = self.client.post(url, {"action": "delete", "expected_version": 5})
        self.assertRedirects(response, f"/ui/projects/{self.project.id}/?msg=record_deleted")
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_pages_use_local_assets_only(self):
        page = self.client.get("/ui/projects/").content.decode()
        self.assertIn("/static/presentation/app.css", page)
        self.assertNotIn("cdn", page.lower())
        self.assertIn('lang="zh-Hant"', page)
