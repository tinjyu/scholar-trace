"""Run conversation built from a recorded transcript, and failure explanations."""

import json

from django.test import SimpleTestCase

from apps.presentation import evals
from apps.presentation.case_describe import describe_case
from apps.presentation.eval_story import explain, transcript

ACT = {"work_summary": "润色第 2 节", "work_type": "text_polishing", "mapping_status": "matched",
       "matched_rule_ids": ["writing.polishing"], "reason": "r", "review_items": [{"text": "核对"}]}


def _result():
    return {
        "case_id": "case02", "run": 1, "passed": False,
        "checks": [{"name": "analysis.valid", "ok": True},
                   {"name": "activity_count", "ok": False, "detail": "得到 1 項，期望 {'min': 2, 'max': 2}"},
                   {"name": "confirm.adopt", "ok": False, "detail": "x"}],
        "activities": [ACT], "alignment": {"1": [0]},
        "transcript": [
            {"step": 1, "role": "system", "kind": "prompt", "content": "你是分析器。\n第二行\n第三行",
             "data": None, "ok": None, "check_names": [], "ts": "2026-11-17T18:48:26.653+08:00"},
            {"step": 2, "role": "user", "kind": "request", "content": "## 請求", "data": None},
            {"step": 3, "role": "assistant", "kind": "response", "content": "not json", "data": None},
            {"step": 4, "role": "validator", "kind": "validation", "content": "第 1 次输出未通过校验",
             "data": {"attempt": 1, "ok": False, "errors": [{"loc": ["activities"], "msg": "缺少"}]},
             "ok": False, "check_names": []},
            {"step": 5, "role": "user", "kind": "request", "content": "上一次輸出未通過校驗",
             "data": {"correction": True, "attempt": 1}},
            {"step": 6, "role": "assistant", "kind": "response", "content": json.dumps({"activities": [ACT]}),
             "data": {"activities": [ACT]}, "ok": False, "check_names": ["activity_count"]},
            {"step": 7, "role": "sim_user", "kind": "review", "content": "查看全部记录的核查状态",
             "data": {"review_step": 1, "expect_status": "in_progress"}},
            {"step": 8, "role": "app", "kind": "review", "content": "核查状态：记录 1：in_progress（1/4）",
             "data": {"review_step": 1}, "ok": True, "check_names": []},
            "garbage",
        ],
    }


class TranscriptTests(SimpleTestCase):
    def test_turns_from_recorded_transcript(self):
        case = evals.cases_by_id()["case02"]
        turns = transcript(case, _result())
        self.assertEqual([t["number"] for t in turns], list(range(1, 8)))
        prompt, request, first, check, retry, second, review = turns
        self.assertTrue(prompt["collapse"])
        self.assertEqual(prompt["ts"], "18:48:26")
        self.assertIn(("用户原话", describe_case(case)["input"]["request"]), request["lines"])
        self.assertEqual(first["activities"], [])
        self.assertFalse(check["ok"])
        self.assertEqual(check["lines"], [("错误", "activities：缺少")])
        self.assertEqual(retry["role_label"], "系统")
        self.assertIn("要求重试（第 1 次）", retry["title"])
        self.assertEqual(second["title"], "模型回复（第 2 次）")
        self.assertFalse(second["ok"])
        self.assertIn("拆分数量不对：模型拆成了 1 项，应拆成 2 项工作", second["fails"])
        self.assertEqual(second["activities"][0]["aligned_to"], "第 2 项「润色、第 2 节」")
        self.assertEqual(review["text"], "检查：所有记录的核查状态应为「核查中」")
        self.assertEqual(review["reply"], "核查状态：记录 1：「核查中」（1/4）")
        self.assertTrue(review["ok"])

    def test_explanations_are_plain_language(self):
        desc = describe_case(evals.cases_by_id()["case02"])
        cases = [
            ({"name": "activity[0]->0.forbidden_rules", "detail": "錯引禁止條款 ['writing.polishing']"},
             "第 1 项「文献对比」引用了不能引用的条款「润色加工」"),
            ({"name": "activity[1].found", "detail": "漏項"}, "漏掉了第 2 项「润色、第 2 节」：模型没有拆出这项工作"),
            ({"name": "review_steps[1].status", "detail": "completed（4/4），期望 in_progress"},
             "核查第 2 步（检查：所有记录的核查状态应为「核查中」）没通过，实际是「已完成」（4/4）"),
        ]
        for check, text in cases:
            with self.subTest(check=check["name"]):
                self.assertEqual(explain({**check, "ok": False}, desc), text)

    def test_missing_case_and_empty_result_do_not_crash(self):
        self.assertEqual(transcript(None, {}), [])
        self.assertTrue(transcript(None, _result()))
