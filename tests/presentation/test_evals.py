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
    def test_list_is_newest_first_with_matrix(self):
        response = self.client.get("/ui/evals/")
        self.assertEqual(response.status_code, 200)
        names = [r["name"] for r in response.context["reports"]]
        self.assertEqual(names, [NAME, "rollout_20251231_090000", "rollout_20240101_000000"])
        latest, mocked, broken = response.context["reports"]
        self.assertEqual((latest["passed"], latest["runs"], latest["repeat"]), (3, 4, 2))
        self.assertFalse(latest["mock"])
        self.assertTrue(mocked["mock"])
        self.assertTrue(broken["broken"])
        rows = {r["case_id"]: [c["passed"] for c in r["cells"]] for r in latest["matrix"]["rows"]}
        self.assertEqual(rows, {"case01": [True, True], "case07": [True, False]})
        html = response.content.decode()
        self.assertIn('href="/ui/evals/"', html)  # nav entry
        self.assertIn('class="cell fail"', html)
        self.assertIn(f"/ui/evals/reports/{NAME}/case07/2/", html)
        self.assertNotIn("secret", html)  # non-rollout files are ignored

    def test_report_detail_shows_metrics_and_failures(self):
        response = self.client.get(f"/ui/evals/reports/{NAME}/")
        self.assertEqual(response.status_code, 200)
        labels = dict(response.context["metrics"])
        self.assertEqual(labels["总通过"], "3/4（75%）")
        failed = [r for r in response.context["runs"] if not r["passed"]]
        self.assertEqual([(r["case_id"], r["run"]) for r in failed], [("case07", 2)])
        self.assertContains(response, "activity[0]-&gt;0.mapping_status")

    def test_run_detail_has_case_outputs_records_and_failed_checks_first(self):
        response = self.client.get(f"/ui/evals/reports/{NAME}/case07/2/")
        self.assertEqual(response.status_code, 200)
        checks = response.context["checks"]
        self.assertFalse(checks[0]["ok"])
        self.assertTrue(all(c["ok"] for c in checks[response.context["failed_count"]:]))
        self.assertEqual(response.context["case"]["id"], "case07")
        self.assertContains(response, response.context["case"]["request"])
        self.assertContains(response, 'class="check fail"')
        self.assertTrue(response.context["activities"])
        self.assertTrue(response.context["raw_outputs"])

        ok = self.client.get(f"/ui/evals/reports/{NAME}/case01/1/")
        self.assertTrue(ok.context["records"])
        self.assertTrue(ok.context["exports"])
        self.assertContains(ok, "AI 使用說明")

    def test_api_key_is_redacted(self):
        with mock.patch.dict("os.environ", {"SCHOLAR_TRACE_LLM_API_KEY": "sk-fixture-secret-0000"}):
            response = self.client.get(f"/ui/evals/reports/{NAME}/case07/2/")
        self.assertNotContains(response, "sk-fixture-secret-0000")
        self.assertContains(response, "leaked *** here")

    def test_names_are_whitelisted(self):
        for path in ["/ui/evals/reports/secret/", "/ui/evals/reports/..%2Fsecret/",
                     "/ui/evals/reports/rollout_20260101_120000.json/",
                     "/ui/evals/reports/rollout_20240101_000000/",  # unreadable JSON
                     "/ui/evals/reports/rollout_20991231_000000/",
                     f"/ui/evals/reports/{NAME}/case99/1/", f"/ui/evals/reports/{NAME}/..%2F/1/",
                     f"/ui/evals/reports/{NAME}/case01/9/"]:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
        self.assertIsNone(evals.report_path("../../.env"))
        self.assertIsNone(evals.report_path("rollout_20260101_120000/../x"))

    def test_cases_page_lists_all_cases(self):
        response = self.client.get("/ui/evals/cases/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["cases"]), 10)
        for case in response.context["cases"]:
            self.assertContains(response, to_hans(case["title"]))
            self.assertContains(response, to_hans(case["request"]))
