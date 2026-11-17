"""Extraction pipeline tests with fixed outputs; no network access."""

import io
import json
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from apps.contracts import DraftBatch
from apps.extraction import adapter, llm, prompt, rules, service, validator
from apps.extraction.validator import AnalysisError

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
RULES_DIR = FIXTURES / "rules"


def fixture(name):
    return (FIXTURES / "analysis" / name).read_text(encoding="utf-8")


class FakeProject:
    def __init__(self, project_type="paper", requirements="本課程禁止使用 AI 撰寫結論。"):
        self.id = uuid.uuid4()
        self.name = "測試論文"
        self.project_type = project_type
        self.description = "研究 AI 倫理"
        self.requirements = requirements


class RuleLoadingTests(SimpleTestCase):
    def test_load_catalog_and_snapshot(self):
        catalog = rules.load_catalog(RULES_DIR)
        self.assertEqual(catalog.version, "test-2026")
        self.assertEqual(catalog.rule_set_id, "test-guide")
        ref = catalog.get("test.polishing").ref()
        self.assertEqual(ref.rule_version, "test-2026")
        self.assertEqual(ref.usage_level, "需標註")
        self.assertEqual(ref.source_url, "https://example.invalid/guide.pdf")
        self.assertIs(rules.load_catalog(RULES_DIR), catalog)  # cached by mtime

    def test_project_type_filter(self):
        catalog = rules.load_catalog(RULES_DIR)
        paper = {e.rule.rule_id for e in catalog.for_project("paper")}
        thesis = {e.rule.rule_id for e in catalog.for_project("thesis")}
        self.assertNotIn("test.drafting", paper)
        self.assertIn("test.drafting", thesis)
        self.assertEqual(set(catalog.refs("thesis")), thesis)

    def test_invalid_rule_files_fail_loudly(self):
        base = {"rule_set_id": "x", "version": "1", "rules": []}
        rule = {"rule_id": "a", "title": "t", "text": "x", "source_ref": "p1"}
        with self.assertRaises(rules.RuleFileError):
            rules.parse_rule_sets([("dup.json", {**base, "rules": [rule, rule]})])
        with self.assertRaises(rules.RuleFileError):
            rules.parse_rule_sets([("bad.json", {**base, "rules": [
                {**rule, "applies_to_work_types": ["essay"]}]})])

    def test_multiple_rule_sets_version_string(self):
        catalog = rules.parse_rule_sets([
            ("a.json", {"rule_set_id": "a", "version": "1", "rules": []}),
            ("b.json", {"rule_set_id": "b", "version": "2", "rules": []}),
        ])
        self.assertEqual(catalog.version, "a@1;b@2")

    def test_missing_directory_gives_empty_catalog(self):
        catalog = rules.load_catalog(FIXTURES / "does-not-exist")
        self.assertEqual(catalog.entries, {})


class PromptTests(SimpleTestCase):
    def test_instructions_include_rules_requirements_and_guidance(self):
        catalog = rules.load_catalog(RULES_DIR)
        text = prompt.analysis_instructions(FakeProject(), catalog)
        self.assertIn("test.polishing", text)
        self.assertNotIn("test.drafting", text)  # thesis-only rule
        self.assertIn("本課程禁止使用 AI 撰寫結論", text)
        self.assertIn("needs_context", text)
        self.assertIn("複合請求必須拆開", text)
        self.assertIn("不得編造條款", text)
        messages = prompt.build_messages(FakeProject(), catalog, "潤色第 2 節", "已有初稿")
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertIn("已有初稿", messages[1]["content"])

    def test_host_instructions_mention_adapter(self):
        text = prompt.host_agent_instructions(FakeProject(), rules.load_catalog(RULES_DIR))
        self.assertIn("python -m apps.extraction.adapter submit", text)

    def test_empty_catalog_tells_model_not_to_match(self):
        text = prompt.analysis_instructions(FakeProject(), rules.RuleCatalog())
        self.assertIn("規則庫目前沒有適用", text)


class ValidatorTests(SimpleTestCase):
    def setUp(self):
        self.catalog = rules.load_catalog(RULES_DIR)

    def test_valid_compound_analysis(self):
        result = validator.validate_analysis(fixture("compound.json"), self.catalog, "paper")
        self.assertEqual([a.work_type for a in result.activities], ["literature_review", "text_polishing"])

    def test_noisy_output_is_cleaned(self):
        result = validator.validate_analysis(fixture("noisy_output.txt"), self.catalog, "paper")
        activity = result.activities[0]
        self.assertEqual(activity.reason, "AI 協助找出錯誤。")
        self.assertEqual(activity.review_items[0].text, "執行測試確認修正有效")

    def test_json_extraction_variants(self):
        self.assertEqual(validator.extract_json_object('前言 {"a": 1} 後記 {"b": 2}'), {"a": 1})
        self.assertEqual(validator.extract_json_object('{bad} {"a": {"b": "}"}}'), {"a": {"b": "}"}})
        with self.assertRaises(AnalysisError):
            validator.extract_json_object("沒有 JSON")

    def test_invented_rule_id_is_rejected_with_location(self):
        with self.assertRaises(AnalysisError) as ctx:
            validator.validate_analysis(fixture("invented_rule.json"), self.catalog, "paper")
        self.assertEqual(ctx.exception.errors[0]["loc"], ["activities", 0, "matched_rule_ids", 0])
        self.assertIn("guide.made_up", ctx.exception.errors[0]["msg"])

    def test_rule_not_applicable_to_project_type(self):
        data = json.loads(fixture("invented_rule.json"))
        data["activities"][0]["matched_rule_ids"] = ["test.drafting"]
        with self.assertRaises(AnalysisError) as ctx:
            validator.validate_analysis(data, self.catalog, "paper")
        self.assertIn("不适用", ctx.exception.errors[0]["msg"])
        validator.validate_analysis(data, self.catalog, "thesis")

    def test_schema_errors_are_specific(self):
        data = json.loads(fixture("compound.json"))
        data["activities"][0]["work_type"] = "essay_writing"
        data["activities"][1]["matched_rule_ids"] = []
        with self.assertRaises(AnalysisError) as ctx:
            validator.validate_analysis(data, self.catalog, "paper")
        locs = [e["loc"] for e in ctx.exception.errors]
        self.assertIn(["activities", 0, "work_type"], locs)
        self.assertTrue(any(loc[:2] == ["activities", 1] for loc in locs))
        self.assertIn("essay_writing", ctx.exception.errors[0]["msg"])

    def test_bare_list_is_accepted(self):
        data = json.loads(fixture("compound.json"))["activities"]
        self.assertEqual(len(validator.validate_analysis(data, self.catalog).activities), 2)


class DraftServiceTests(SimpleTestCase):
    def setUp(self):
        self.catalog = rules.load_catalog(RULES_DIR)
        self.store = service.DraftStore()

    def test_build_draft_adds_ids_and_rule_snapshots(self):
        project = FakeProject()
        analysis = validator.validate_analysis(fixture("compound.json"), self.catalog, "paper")
        draft = service.build_draft(project, analysis, self.catalog, agent_name="codex", model_name="m")
        self.assertIsInstance(draft, DraftBatch)
        self.assertEqual(draft.project_id, project.id)
        self.assertEqual(draft.rule_version, "test-2026")
        self.assertEqual(len({a.id for a in draft.activities}), 2)
        self.assertEqual(draft.activities[1].rules[0].title, "語言潤色")
        self.assertEqual(draft.status, "pending")
        summary = service.draft_summary(draft)
        self.assertIn("[润色]", summary)
        self.assertIn("測試第 2 條", summary)

    def test_store_round_trip(self):
        project = FakeProject()
        with mock.patch.object(service, "store", self.store):
            draft = service.submit_analysis(project, fixture("compound.json"), self.catalog)
        self.assertEqual(self.store.get(draft.operation_id), draft)
        self.assertEqual(self.store.get(str(draft.operation_id)), draft)
        self.assertIsNone(self.store.get("not-a-uuid"))
        self.assertEqual(self.store.for_project(project.id), [draft])
        self.store.mark_confirmed(draft.operation_id, [draft.activities[0].id])
        self.assertEqual(self.store.get(draft.operation_id).status, "confirmed")
        self.assertEqual(self.store.for_project(project.id, "pending"), [])

    def test_store_evicts_oldest(self):
        store = service.DraftStore(limit=2)
        project = FakeProject()
        analysis = validator.validate_analysis(fixture("compound.json"), self.catalog)
        drafts = [store.put(service.build_draft(project, analysis, self.catalog)) for _ in range(3)]
        self.assertIsNone(store.get(drafts[0].operation_id))
        self.assertIsNotNone(store.get(drafts[2].operation_id))


class LLMTests(SimpleTestCase):
    def setUp(self):
        self.catalog = rules.load_catalog(RULES_DIR)

    def test_retry_once_with_validation_errors(self):
        outputs = iter([fixture("invented_rule.json"), fixture("noisy_output.txt")])
        seen = []

        def complete(messages):
            seen.append(messages)
            return next(outputs)

        outcome = llm.analyze(FakeProject(), self.catalog, "幫我除錯", complete=complete, model_name="fake")
        self.assertIsNotNone(outcome.analysis)
        self.assertEqual(outcome.attempts, 2)
        self.assertEqual(len(seen[1]), 4)
        self.assertIn("guide.made_up", seen[1][-1]["content"])

    def test_on_event_records_the_conversation_in_order(self):
        outputs = iter([fixture("invented_rule.json"), fixture("noisy_output.txt")])
        seen, events = [], []

        def complete(messages):
            seen.append([dict(m) for m in messages])
            return next(outputs)

        outcome = llm.analyze(FakeProject(), self.catalog, "幫我除錯", complete=complete,
                              on_event=events.append)
        self.assertIsNotNone(outcome.analysis)
        kinds = [(e["type"], e.get("role"), e["attempt"]) for e in events]
        self.assertEqual(kinds, [("message", "system", 0), ("message", "user", 0),
                                 ("response", None, 1), ("validation", None, 1),
                                 ("message", "user", 1), ("response", None, 2),
                                 ("validation", None, 2)])
        # Events carry exactly the texts sent to and received from the model.
        self.assertEqual([events[0]["content"], events[1]["content"]],
                         [m["content"] for m in seen[0]])
        self.assertEqual(events[4]["content"], seen[1][-1]["content"])
        self.assertTrue(events[4]["correction"])
        self.assertEqual(events[2]["content"], outcome.raw_outputs[0])
        self.assertFalse(events[3]["ok"])
        self.assertEqual(events[3]["errors"], outcome.errors[0])
        self.assertTrue(events[6]["ok"])

    def test_no_correction_event_after_last_attempt(self):
        events = []
        llm.analyze(FakeProject(), self.catalog, "x", complete=lambda m: "not json",
                    on_event=events.append)
        self.assertEqual([e["type"] for e in events],
                         ["message", "message", "response", "validation", "message",
                          "response", "validation"])

    def test_gives_up_after_two_attempts(self):
        outcome = llm.analyze(FakeProject(), self.catalog, "x", complete=lambda m: "not json")
        self.assertIsNone(outcome.analysis)
        self.assertEqual(outcome.attempts, 2)
        self.assertEqual(len(outcome.errors), 2)

    def test_config_reads_environment_only(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(llm.LLMNotConfigured):
                llm.LLMConfig.from_env()
        env = {"SCHOLAR_TRACE_LLM_BASE_URL": "http://localhost:1/v1",
               "SCHOLAR_TRACE_LLM_API_KEY": "k", "SCHOLAR_TRACE_LLM_MODEL": "m"}
        with mock.patch.dict("os.environ", env, clear=True):
            config = llm.LLMConfig.from_env()
        self.assertEqual((config.model, config.timeout), ("m", 120.0))


class AdapterTests(SimpleTestCase):
    def run_cli(self, *argv, response=None, error=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(adapter, "request", side_effect=error, return_value=response) as call, \
                redirect_stdout(stdout), redirect_stderr(stderr):
            code = adapter.main(["--server", "http://127.0.0.1:9"] + list(argv))
        return code, stdout.getvalue(), stderr.getvalue(), call

    def test_submit_prints_summary_and_link(self):
        path = str(FIXTURES / "analysis" / "compound.json")
        code, out, _, call = self.run_cli(
            "submit", "--project", "p1", "--file", path, "--agent-name", "codex",
            response={"summary": "已分析 2 項", "confirm_url": "http://127.0.0.1:8000/ui/drafts/x/"})
        self.assertEqual(code, 0)
        self.assertIn("http://127.0.0.1:8000/ui/drafts/x/", out)
        method, path_arg, body = call.call_args.args[1:4]
        self.assertEqual((method, path_arg), ("POST", "/drafts"))
        self.assertEqual(body["agent_name"], "codex")
        self.assertEqual(len(body["analysis"]["activities"]), 2)

    def test_non_json_file_is_sent_as_text(self):
        path = str(FIXTURES / "analysis" / "noisy_output.txt")
        _, _, _, call = self.run_cli("submit", "--project", "p1", "--file", path,
                                     response={"summary": "", "confirm_url": ""})
        self.assertIsInstance(call.call_args.args[3]["analysis"], str)

    def test_validation_errors_exit_2(self):
        error = adapter.AdapterError("x", 400, {"message": "分析未通過校驗", "errors": [
            {"loc": ["activities", 0, "matched_rule_ids", 0], "msg": "條款 ID 不存在"}]})
        code, _, err, _ = self.run_cli("submit", "--project", "p1", "--file",
                                       str(FIXTURES / "analysis" / "invented_rule.json"), error=error)
        self.assertEqual(code, 2)
        self.assertIn("activities.0.matched_rule_ids.0", err)

    def test_connection_error_exit_1(self):
        code, _, err, _ = self.run_cli("projects", error=adapter.AdapterError("無法連接"))
        self.assertEqual(code, 1)
        self.assertIn("無法連接", err)

    def test_prompt_and_projects(self):
        code, out, _, _ = self.run_cli("prompt", "--project", "p1", response={"instructions": "分析指令"})
        self.assertEqual((code, out.strip()), (0, "分析指令"))
        code, out, _, _ = self.run_cli("projects", response={"projects": [
            {"id": "p1", "project_type": "paper", "name": "論文"}]})
        self.assertIn("p1\tpaper\t論文", out)
