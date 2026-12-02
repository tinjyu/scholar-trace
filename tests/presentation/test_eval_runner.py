"""Starting evaluations from the web panel; the child process is mocked."""

import json
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings

from apps.presentation import eval_runner

REPORTS = Path(__file__).resolve().parent.parent / "fixtures" / "eval_reports"
LLM_ENV = {"SCHOLAR_TRACE_LLM_BASE_URL": "https://llm.invalid/v1",
           "SCHOLAR_TRACE_LLM_API_KEY": "sk-test-secret-1234", "SCHOLAR_TRACE_LLM_MODEL": "m"}
NO_LLM = {k: "" for k in LLM_ENV}


class FakePopen:
    pid = 424242

    def __init__(self, cmd, **kwargs):
        self.cmd, self.kwargs = cmd, kwargs
        self.returncode = None
        FakePopen.last = self

    def poll(self):
        return self.returncode


class RunnerTestCase(SimpleTestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.state, True)
        patches = [override_settings(SCHOLAR_TRACE_EVAL_STATE_DIR=self.state,
                                     SCHOLAR_TRACE_REPORTS_DIR=REPORTS),
                   mock.patch.object(eval_runner.subprocess, "Popen", FakePopen),
                   mock.patch.dict(eval_runner._children, clear=True)]
        for p in patches:
            p.enable() if hasattr(p, "enable") else p.start()
            self.addCleanup(p.disable if hasattr(p, "disable") else p.stop)

    def post(self, **data):
        form = {"cases": ["case01", "case03"], "repeat": "2", "concurrency": "3", "mode": "mock"}
        form.update(data)
        return self.client.post("/ui/evals/run/", form)

    def write_log(self, text):
        state = json.loads((self.state / "current.json").read_text(encoding="utf-8"))
        (self.state / state["log"]).write_text(text, encoding="utf-8")


class StartEvalTests(RunnerTestCase):
    def test_form_defaults_to_all_cases(self):
        response = self.client.get("/ui/evals/")
        self.assertEqual(len(response.context["form"]["cases"]), 10)
        self.assertContains(response, 'name="cases" value="case10" checked')

    def test_mock_run_starts_run_cases_on_eval_db(self):
        response = self.post()
        self.assertRedirects(response, "/ui/evals/run/", fetch_redirect_response=False)
        cmd = FakePopen.last.cmd
        self.assertEqual(Path(cmd[1]).parts[-2:], ("scripts", "run_cases.py"))
        self.assertEqual(cmd[cmd.index("--db") + 1], "scholar_trace_c")
        self.assertEqual(cmd[cmd.index("--repeat") + 1], "2")
        self.assertEqual(cmd[cmd.index("--concurrency") + 1], "3")
        self.assertIn("--mock", cmd)
        self.assertEqual([cmd[i + 1] for i, a in enumerate(cmd) if a == "--case"], ["case01", "case03"])
        self.assertEqual(FakePopen.last.kwargs["env"]["POSTGRES_DB"], "scholar_trace_c")

        status = self.client.get("/ui/evals/run/status").json()["job"]
        self.assertTrue(status["running"])
        self.assertEqual((status["done"], status["total"]), (0, 4))

    def test_progress_is_parsed_and_finish_points_to_report(self):
        self.post()
        self.write_log("case01#1 PASS (1.2s)\ncase03#1 FAIL (2.0s)\n")
        job = self.client.get("/ui/evals/run/status").json()["job"]
        self.assertEqual(job["done"], 2)
        self.assertEqual([r["passed"] for r in job["results"]], [True, False])
        self.assertIsNone(job["report"])
        page = self.client.get("/ui/evals/run/")
        self.assertContains(page, "case03#1 FAIL")

        self.write_log("case01#1 PASS (1.2s)\ncase03#1 FAIL (2.0s)\ncase01#2 PASS (1s)\n"
                       "case03#2 PASS (1s)\n通過 3/4；報告：reports/rollout_20260101_120000.md，"
                       "/x/reports/rollout_20260101_120000.json\n")
        FakePopen.last.returncode = 1
        job = self.client.get("/ui/evals/run/status").json()["job"]
        self.assertFalse(job["running"])
        self.assertFalse(job["failed"])
        self.assertEqual((job["done"], job["passed"]), (4, 3))
        self.assertEqual(job["report"], "rollout_20260101_120000")

    def test_crashed_run_shows_log_without_api_key(self):
        with mock.patch.dict("os.environ", LLM_ENV):
            self.post(mode="real")
            self.write_log("Traceback\nRuntimeError: bad key sk-test-secret-1234\n")
            FakePopen.last.returncode = 1
            job = self.client.get("/ui/evals/run/status").json()["job"]
        self.assertTrue(job["failed"])
        self.assertIn("RuntimeError", job["log_tail"])
        self.assertNotIn("sk-test-secret-1234", job["log_tail"])

    def test_only_one_run_at_a_time(self):
        self.post()
        first = FakePopen.last
        response = self.post()
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "已有评测在执行", status_code=400)
        self.assertIs(FakePopen.last, first)
        first.returncode = 0
        self.assertEqual(self.post().status_code, 302)

    def test_real_model_without_llm_config_gives_clear_message(self):
        with mock.patch.dict("os.environ", NO_LLM):
            page = self.client.get("/ui/evals/")
            self.assertContains(page, "SCHOLAR_TRACE_LLM_API_KEY")
            self.assertTrue(page.context["form"]["mock"])
            response = self.post(mode="real")
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "未设置 LLM 环境变量", status_code=400)
        self.assertFalse((self.state / "current.json").exists())

    def test_real_model_with_llm_config(self):
        with mock.patch.dict("os.environ", LLM_ENV):
            self.assertEqual(self.post(mode="real", cases=["case01"], repeat="1").status_code, 302)
        self.assertNotIn("--mock", FakePopen.last.cmd)

    def test_invalid_input_is_rejected(self):
        for data in ({"cases": []}, {"cases": ["../x"]}, {"repeat": "0"}, {"repeat": "abc"},
                     {"concurrency": "99"}):
            with self.subTest(data=data):
                self.assertEqual(self.post(**data).status_code, 400)
        self.assertFalse((self.state / "current.json").exists())

    def test_progress_page_without_job(self):
        self.assertContains(self.client.get("/ui/evals/run/"), "还没有从网页发起过评测")
        self.assertIsNone(self.client.get("/ui/evals/run/status").json()["job"])


class ReportRedactionTests(SimpleTestCase):
    def test_run_cases_reports_never_contain_the_api_key(self):
        from scripts import run_cases as rc

        result = rc.RunResult(case_id="case01", run=1, error="401 key=sk-test-secret-1234")
        meta = {"started_at": "2026-01-02 03:04:05", "mock": False, "model": "m", "db": "x",
                "repeat": 1, "concurrency": 1}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict("os.environ", LLM_ENV):
            md, js = rc.write_reports([result], meta, [], Path(tmp))
            for path in (md, js):
                self.assertNotIn("sk-test-secret-1234", path.read_text(encoding="utf-8"))
            self.assertIn("key=***", js.read_text(encoding="utf-8"))
