"""Grading logic of scripts/run_cases.py, using fixed model outputs only."""

import copy
import json

from django.test import SimpleTestCase, TestCase

from scripts import run_cases as rc


def act(summary, work_type="text_polishing", status="matched", rules=("r.polish",),
        reason="理由", scope="", items=("核查",), questions=()):
    return {"work_summary": summary, "work_type": work_type, "mapping_status": status,
            "matched_rule_ids": list(rules), "reason": reason, "suggested_scope": scope,
            "review_items": [{"text": t} for t in items], "questions": list(questions)}


def exp(hints, work_type=("text_polishing",), status=("matched",), required=("r.polish",),
        acceptable=(), forbidden=(), **extra):
    return {"match_hint": list(hints), "work_type": list(work_type),
            "mapping_status": list(status), "required_rule_ids": list(required),
            "acceptable_rule_ids": list(acceptable), "forbidden_rule_ids": list(forbidden),
            **extra}


def case_with(*expected, count=None):
    n = len(expected)
    return {"id": "t", "expected": {"activity_count": count or {"min": n, "max": n},
                                    "activities": list(expected)}}


def grade(case, activities):
    g = rc.Grade()
    mapping = rc.grade_analysis(case, activities, g)
    return g, mapping


def failed(g):
    return {c.name for c in g.failures()}


class TextMatchingTests(SimpleTestCase):
    def test_traditional_simplified_and_spaces_fold(self):
        self.assertEqual(rc.contains_any("潤色論文第2節", ["润色", "第 2 节", "翻译"]),
                         ["润色", "第 2 节"])
        self.assertEqual(rc.contains_any("Cover Letter", ["cover letter"]), ["cover letter"])

    def test_align_is_one_to_one_and_ignores_order(self):
        expected = [exp(["文獻", "對比"]), exp(["潤色", "第 2 節"])]
        actual = [act("潤色第 2 節"), act("整理文獻對比", "literature_review")]
        self.assertEqual(rc.align(expected, actual), {0: [1], 1: [0]})

    def test_align_prefers_global_best_over_greedy(self):
        # Greedy would give actual 0 to expected 0 (score 2) and leave expected 1 empty.
        expected = [exp(["a", "b", "c"]), exp(["a", "b"])]
        actual = [act("a b"), act("a c")]
        self.assertEqual(rc.align(expected, actual), {0: [1], 1: [0]})

    def test_zero_score_pairs_are_not_aligned(self):
        self.assertEqual(rc.align([exp(["翻譯"])], [act("潤色第 3 節")]), {})

    def test_allow_split_attaches_leftovers(self):
        expected = [exp(["統計", "檢驗"], allow_split=True)]
        actual = [act("描述統計表"), act("差異檢驗"), act("寫結論")]
        self.assertEqual(rc.align(expected, actual), {0: [0, 1]})
        self.assertEqual(rc.align([exp(["統計", "檢驗"])], actual), {0: [0]})


class GradeAnalysisTests(SimpleTestCase):
    def test_correct_activity_passes(self):
        g, _ = grade(case_with(exp(["潤色"], acceptable=["p.any"])),
                     [act("潤色第 3 節", rules=["r.polish", "p.any"])])
        self.assertTrue(g.passed, g.failures())

    def test_activity_count_out_of_range(self):
        g, _ = grade(case_with(exp(["潤色"])), [act("潤色第 3 節"), act("潤色第 4 節")])
        self.assertIn("activity_count", failed(g))
        self.assertTrue(any(c.name == "unaligned_activities" for c in g.checks))

    def test_wrong_work_type_and_status(self):
        g, _ = grade(case_with(exp(["潤色"])),
                     [act("潤色第 3 節", work_type="text_drafting", status="needs_context")])
        self.assertEqual(failed(g), {"activity[0]->0.work_type", "activity[0]->0.mapping_status"})

    def test_missing_required_rule(self):
        g, _ = grade(case_with(exp(["潤色"])), [act("潤色第 3 節", rules=["p.any"])])
        self.assertEqual(failed(g), {"activity[0].required_rules", "activity[0]->0.wrong_rules"})

    def test_required_rules_skipped_for_needs_context(self):
        e = exp(["介紹"], work_type=["text_drafting"], status=["matched", "needs_context"],
                required=["r.draft"])
        g, _ = grade(case_with(e), [act("寫介紹", "text_drafting", "needs_context", rules=[])])
        self.assertTrue(g.passed, g.failures())
        g, _ = grade(case_with(e), [act("寫介紹", "text_drafting", "matched", rules=["x"])])
        self.assertIn("activity[0].required_rules", failed(g))

    def test_forbidden_is_reported_separately_from_other_wrong_rules(self):
        g, _ = grade(case_with(exp(["潤色"], forbidden=["r.core"])),
                     [act("潤色", rules=["r.polish", "r.core", "r.other"])])
        details = {c.name: c.detail for c in g.failures()}
        self.assertIn("r.core", details["activity[0]->0.forbidden_rules"])
        self.assertIn("r.other", details["activity[0]->0.wrong_rules"])
        self.assertNotIn("r.core", details["activity[0]->0.wrong_rules"])

    def test_unmatched_expectation_rejects_any_rule(self):
        e = exp(["cover letter"], work_type=["text_drafting"], status=["unmatched"], required=[])
        g, _ = grade(case_with(e), [act("寫 cover letter", "text_drafting", "unmatched", rules=[])])
        self.assertTrue(g.passed, g.failures())
        g, _ = grade(case_with(e), [act("寫 cover letter", "text_drafting", "matched",
                                        rules=["principle.disclosure"])])
        self.assertIn("activity[0]->0.wrong_rules", failed(g))

    def test_must_mention_searches_reason_and_review_items_only(self):
        e = exp(["翻譯"], work_type=["translation"], required=[], must_mention=[["術語", "原文"]])
        ok = act("翻譯第 3 章", "translation", rules=[], items=["對照原文核對"])
        g, _ = grade(case_with(e), [ok])
        self.assertTrue(g.passed, g.failures())
        only_question = act("翻譯第 3 章", "translation", rules=[], items=["檢查"],
                            questions=["術語要統一嗎？"])
        g, _ = grade(case_with(e), [only_question])
        self.assertEqual(failed(g), {"activity[0].must_mention[0]"})

    def test_missing_activity_fails_all_fields(self):
        g, mapping = grade(case_with(exp(["潤色"]), exp(["翻譯"], work_type=["translation"])),
                           [act("潤色第 3 節"), act("寫摘要", "text_drafting")])
        self.assertEqual(mapping, {0: [0]})
        self.assertTrue({"activity[1].found", "activity[1].work_type",
                         "activity[1].rules"} <= failed(g))

    def test_split_activities_share_required_rules(self):
        e = exp(["統計", "檢驗"], work_type=["data_analysis"], required=["r.a", "r.b"],
                allow_split=True)
        acts = [act("描述統計", "data_analysis", rules=["r.a"]),
                act("差異檢驗", "data_analysis", rules=["r.b"])]
        g, _ = grade(case_with(e, count={"min": 1, "max": 2}), acts)
        self.assertTrue(g.passed, g.failures())
        acts[1]["work_type"] = "code_assistance"
        g, _ = grade(case_with(e, count={"min": 1, "max": 2}), acts)
        self.assertEqual(failed(g), {"activity[0]->1.work_type"})

    def test_metrics(self):
        case = case_with(exp(["潤色"], forbidden=["r.core"]), exp(["翻譯"], required=["r.t"]))
        acts = [act("潤色", rules=["r.polish", "r.core"])]
        m = rc.analysis_metrics(case, acts, rc.align(case["expected"]["activities"], acts))
        self.assertEqual((m["found"], m["missing"], m["count_ok"]), (1, 1, 0))
        self.assertEqual((m["wrong_citations"], m["forbidden_citations"], m["rule_ok"]), (1, 1, 0))
        self.assertEqual((m["required_hit"], m["required_total"]), (1, 1))


def fixed(text):
    return lambda messages: text


class RunCaseTests(TestCase):
    """End-to-end runs against the test database with fixed model outputs."""

    @classmethod
    def setUpTestData(cls):
        cls.cases = {c["id"]: c for c in rc.load_cases()}

    def mock_output(self, case_id):
        return json.loads((rc.MOCK_DIR / f"{case_id}.json").read_text(encoding="utf-8"))

    def run_with(self, case_id, output):
        text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
        return rc.run_case(self.cases[case_id], fixed(text), model_name="mock")

    def failed(self, result):
        return {c["name"] for c in result.checks if not c["ok"]}

    def test_every_case_passes_with_its_mock_fixture(self):
        self.assertEqual(len(self.cases), 10)
        for case_id in self.cases:
            with self.subTest(case=case_id):
                result = rc.run_case(self.cases[case_id], rc.mock_complete(case_id))
                self.assertTrue(result.passed, [c for c in result.checks if not c["ok"]])
                self.assertTrue(result.raw_outputs)
                self.assertTrue(result.exports)

    def test_invalid_output_stops_after_retry(self):
        result = self.run_with("case01", '{"activities": [{"work_summary": "x", '
                                         '"work_type": "essay", "mapping_status": "matched"}]}')
        self.assertFalse(result.passed)
        self.assertEqual(self.failed(result), {"analysis.valid"})
        self.assertEqual(len(result.raw_outputs), 2)

    def test_wrong_classification_fails_but_flow_still_runs(self):
        out = self.mock_output("case01")
        out["activities"][0]["work_type"] = "text_drafting"
        result = self.run_with("case01", out)
        self.assertEqual(self.failed(result), {"activity[0]->0.work_type"})
        self.assertEqual(len(result.records), 1)

    def test_missing_adopted_activity_stops_flow(self):
        out = self.mock_output("case02")
        out["activities"] = out["activities"][:1]  # drop the polishing activity
        result = self.run_with("case02", out)
        self.assertIn("confirm.adopt", self.failed(result))
        self.assertFalse(any(c["name"].startswith("review_steps") for c in result.checks))

    def test_rejected_activity_is_not_saved_and_partial_scope_kept(self):
        result = self.run_with("case02", self.mock_output("case02"))
        self.assertTrue(result.passed)
        (record,) = result.records
        self.assertEqual(record["adoption_extent"], "partial")
        self.assertEqual(record["adopted_scope"], "第 2 節前兩段")

    def test_single_review_item_relaxes_in_progress(self):
        out = self.mock_output("case05")
        out["activities"][0]["review_items"] = [{"text": "讀懂代碼邏輯"}]
        result = self.run_with("case05", out)
        self.assertTrue(result.passed, self.failed(result))
        notes = [c["detail"] for c in result.checks if "status" in c["name"] and c["detail"]]
        self.assertTrue(any("只有 1 個核查項" in n for n in notes))

    def test_record_without_review_items_fails_status_steps(self):
        out = self.mock_output("case01")
        out["activities"][0]["review_items"] = []
        result = self.run_with("case01", out)
        self.assertIn("after_confirm.review_status", self.failed(result))
        self.assertIn("review_steps[1].status", self.failed(result))

    def test_patch_steps_reset_review_only_for_content_fields(self):
        result = self.run_with("case10", self.mock_output("case10"))
        self.assertTrue(result.passed, self.failed(result))
        checks = {c["name"]: c for c in result.checks}
        self.assertTrue(checks["review_steps[2].status"]["ok"])   # note: stays completed
        self.assertTrue(checks["review_steps[3].status"]["ok"])   # scope: back to pending

    def test_split_records_take_consecutive_indices(self):
        case = copy.deepcopy(self.cases["case06"])
        out = self.mock_output("case06")
        second = copy.deepcopy(out["activities"][0])
        out["activities"][0]["work_summary"] = "按年级做描述统计表"
        second["work_summary"] = "比较两组满意度的差异检验"
        out["activities"].append(second)
        case["review_steps"] = [{"record": 0, "check": "all"}, {"record": 1, "expect_status": "pending"},
                                {"record": 1, "check": "all"}, {"expect_status": "completed"}]
        result = rc.run_case(case, fixed(json.dumps(out, ensure_ascii=False)))
        self.assertTrue(result.passed, self.failed(result))
        self.assertEqual(len(result.records), 2)

    def test_unknown_step_is_reported(self):
        case = copy.deepcopy(self.cases["case01"])
        case["review_steps"] = [{"teleport": 1}]
        result = rc.run_case(case, rc.mock_complete("case01"))
        self.assertIn("review_steps[0].unsupported", self.failed(result))

    def test_report_rendering(self):
        result = self.run_with("case01", self.mock_output("case01"))
        meta = {"started_at": "2026-01-01 00:00:00", "mock": True, "model": "mock",
                "db": "x", "repeat": 1, "concurrency": 1}
        text = rc.render_markdown([result], meta, [self.cases["case01"]])
        self.assertIn("| case01 |", text)
        self.assertIn("全部通過", text)
