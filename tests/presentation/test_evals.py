"""Evaluation panel pages, using fixture reports in tests/fixtures/eval_reports."""

from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings
from opencc import OpenCC

from apps.presentation import evals

to_hans = OpenCC("t2s").convert  # fixture cases are Traditional, pages are shown as Simplified
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
REPORTS = FIXTURES / "eval_reports"
NAME = "rollout_20260101_120000"


@override_settings(SCHOLAR_TRACE_REPORTS_DIR=REPORTS)
class ReportBrowsingTests(SimpleTestCase):
    def test_home_lists_cases_with_latest_result_and_history_tab(self):
        response = self.client.get("/ui/evals/")
        self.assertEqual(response.status_code, 200)
        rows = {r["id"]: r for r in response.context["case_rows"]}
        self.assertEqual(len(rows), 10)
        c07 = rows["case07"]["latest"]
        self.assertEqual((c07["passed"], c07["total"], c07["name"]), (1, 2, NAME))
        self.assertIn("模型判成了「已匹配条款」", c07["reason"])
        self.assertIsNone(rows["case02"]["latest"])
        self.assertEqual(response.context["overview"]["name"], NAME)
        html = response.content.decode()
        self.assertIn("/ui/evals/cases/case07/", html)
        self.assertIn(f"/ui/evals/runs/{NAME}/case07/2/", html)  # trend square
        self.assertIn("查看完整对话", html)
        self.assertNotIn("match_hint", html)
        self.assertNotIn("secret", html)  # non-rollout files are ignored

        history = self.client.get("/ui/evals/?tab=history")
        names = [r["name"] for r in history.context["history"]]
        self.assertEqual(names, [NAME, "rollout_20251231_090000"])
        self.assertEqual(history.context["broken_reports"], ["rollout_20240101_000000"])
        self.assertContains(history, f"/ui/evals/reports/{NAME}/")

    def test_report_page_lists_cases_failed_first(self):
        response = self.client.get(f"/ui/evals/reports/{NAME}/")
        self.assertEqual(response.status_code, 200)
        labels = dict(response.context["metrics"])
        self.assertEqual(labels["总通过"], "3/4（75%）")
        rows = response.context["rows"]
        self.assertEqual([(r["id"], r["passed"], r["total"]) for r in rows],
                         [("case07", 1, 2), ("case01", 2, 2)])
        self.assertEqual(rows[0]["focus_run"], 2)
        self.assertContains(response, f"/ui/evals/runs/{NAME}/case07/2/")
        self.assertNotContains(response, "activity[0]-&gt;0.mapping_status")

    def test_trace_page_reconstructs_conversation_from_old_report(self):
        response = self.client.get(f"/ui/evals/runs/{NAME}/case07/2/")
        self.assertEqual(response.status_code, 200)
        checks = response.context["checks"]
        self.assertFalse(checks[0]["ok"])
        self.assertTrue(all(c["ok"] for c in checks[response.context["failed_count"]:]))
        turns = response.context["turns"]
        self.assertEqual(turns[0]["role"], "user")
        response_turn = [t for t in turns if t["kind"] == "response"][-1]
        self.assertFalse(response_turn["ok"])
        self.assertEqual(response.context["first_fail"]["number"], response_turn["number"])
        self.assertContains(response, f'href="#turn-{response_turn["number"]}"')
        self.assertContains(response, "失败在第")
        self.assertContains(response, to_hans(response.context["case"]["request"]))
        self.assertContains(response, 'class="check fail"')
        self.assertContains(response, "复制链接")

        ok = self.client.get(f"/ui/evals/runs/{NAME}/case01/1/")
        self.assertTrue(ok.context["records"])
        self.assertTrue(ok.context["exports"])
        self.assertTrue(any(t["export"] for t in ok.context["turns"]))
        self.assertContains(ok, "AI 使用說明")  # export preview is shown verbatim

    def test_old_urls_redirect(self):
        self.assertRedirects(self.client.get("/ui/evals/cases/"), "/ui/evals/",
                             status_code=301, fetch_redirect_response=False)
        self.assertRedirects(self.client.get(f"/ui/evals/reports/{NAME}/case07/2/"),
                             f"/ui/evals/runs/{NAME}/case07/2/", status_code=301,
                             fetch_redirect_response=False)

    def test_case_page_shows_spec_runs_and_selected_conversation(self):
        response = self.client.get("/ui/evals/cases/case07/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["desc"]["id"], "case07")
        runs = response.context["runs"]
        self.assertEqual([(r["name"], r["run"]) for r in runs], [(NAME, 1), (NAME, 2)])
        self.assertEqual((response.context["selected"]["name"], response.context["selected"]["run"]), (NAME, 1))
        self.assertContains(response, "期望输出")
        self.assertContains(response, "查看原始定义（JSON）")
        picked = self.client.get(f"/ui/evals/cases/case07/?run={NAME}.2")
        self.assertEqual(picked.context["selected"]["run"], 2)
        self.assertContains(picked, "失败在第")
        self.assertEqual(self.client.get("/ui/evals/cases/case99/").status_code, 404)
        self.assertEqual(self.client.get("/ui/evals/cases/..%2Fx/").status_code, 404)

    def test_api_key_is_redacted(self):
        with mock.patch.dict("os.environ", {"SCHOLAR_TRACE_LLM_API_KEY": "sk-fixture-secret-0000"}):
            response = self.client.get(f"/ui/evals/runs/{NAME}/case07/2/")
        self.assertNotContains(response, "sk-fixture-secret-0000")
        self.assertContains(response, "leaked *** here")

    def test_names_are_whitelisted(self):
        for path in ["/ui/evals/reports/secret/", "/ui/evals/reports/..%2Fsecret/",
                     "/ui/evals/reports/rollout_20260101_120000.json/",
                     "/ui/evals/reports/rollout_20240101_000000/",  # unreadable JSON
                     "/ui/evals/reports/rollout_20991231_000000/",
                     f"/ui/evals/reports/{NAME}/case99/1/", f"/ui/evals/reports/{NAME}/..%2F/1/",
                     f"/ui/evals/reports/{NAME}/case01/9/", f"/ui/evals/runs/{NAME}/case99/1/",
                     f"/ui/evals/runs/{NAME}/case01/9/", "/ui/evals/runs/secret/case01/1/"]:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
        self.assertIsNone(evals.report_path("../../.env"))
        self.assertIsNone(evals.report_path("rollout_20260101_120000/../x"))

    def test_home_card_titles_come_from_the_describer(self):
        response = self.client.get("/ui/evals/")
        for row in response.context["case_rows"]:
            self.assertContains(response, row["desc"]["title"])
