"""Plain-language description of the real evaluation cases (tests/cases/*.json)."""

import json
import re

from django.test import SimpleTestCase

from apps.presentation import evals
from apps.presentation.case_describe import describe_case, humanize, short_name
from apps.presentation.run_compare import compare

FIELD_NAMES = ("match_hint", "required_rule_ids", "acceptable_rule_ids", "forbidden_rule_ids",
               "must_mention", "allow_split", "activity_count", "mapping_status", "work_type",
               "adoption_extent", "adopted_scope", "overrides", "expected_after_confirm",
               "review_status", "record_count", "rule_ids_include", "rule_count", "review_steps",
               "patch_record", "expect_status", "expect_contains", "uncheck", "project_type")
ENUMS = ("needs_context", "unmatched", "matched", "not_configured", "in_progress", "pending",
         "text_polishing", "literature_review", "partial")


def _texts(value):
    """Every string in a description, minus the internal check-name patterns."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in ("checks", "found_checks", "kind", "mapping_status"):
                yield from _texts(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _texts(item)
    elif isinstance(value, str):
        yield value


class DescribeRealCasesTests(SimpleTestCase):
    def setUp(self):
        self.cases = evals.load_cases()
        self.assertEqual(len(self.cases), 10)

    def _text(self, case) -> str:
        desc = describe_case(case)
        self.assertIsNotNone(desc)
        return "\n".join(t for t in _texts(desc) if t)

    def test_all_cases_are_plain_language(self):
        for case in self.cases:
            with self.subTest(case=case["id"]):
                text = self._text(case)
                # no JSON syntax, no English field names, no enum codes
                self.assertNotRegex(text, r'[{}]|":|\["|\'\]')
                for name in FIELD_NAMES + ENUMS:
                    self.assertNotRegex(text, rf"\b{name}\b")
                for rid in re.findall(r"[a-z]+\.[a-z_]+", json.dumps(case["expected"])):
                    if rid.startswith(("principle.", "writing.", "research.", "course.")):
                        self.assertNotIn(rid, text)  # rule ids are shown as titles
                self.assertNotIn("類", text)  # converted to Simplified
                self.assertNotIn("类型", text)

    def test_case02_reads_like_the_spec(self):
        desc = describe_case(evals.cases_by_id()["case02"])
        self.assertEqual(desc["input"]["project_type"], "论文")
        self.assertEqual(desc["input"]["project_name"], "多模态检索论文")
        self.assertIn("这 5 篇文献", desc["input"]["request"])
        self.assertEqual(desc["expected"]["count"]["text"], "应拆成 2 项工作")
        lit, polish = desc["expected"]["activities"]
        self.assertEqual(lit["name"], "文献对比")
        self.assertEqual(lit["work_types"], ["文献工作"])
        points = [p["text"] for p in lit["points"]]
        self.assertTrue(any(p.startswith("必须引用「文献对比」") for p in points))
        self.assertIn("不能引用「润色加工」、「撰写参考文献」", points)
        self.assertEqual(len(lit["acceptable"]), 8)
        self.assertIn("必须引用「润色加工」", " ".join(p["text"] for p in polish["points"]))
        summary = desc["confirmation"]["summary"]
        self.assertIn("采用第 2 项「润色、第 2 节」（部分采用，范围「第 2 节前两段」）", summary)
        self.assertIn("不采用第 1 项「文献对比」", summary)
        after = [p["text"] for p in desc["after_confirm"]["points"]]
        self.assertIn("应入库 1 条记录", after)
        self.assertIn("第 2 项「润色、第 2 节」的记录：类别「润色」，含条款「润色加工」", after)
        self.assertTrue(any("待核查" in p for p in after))
        steps = [s["text"] for s in desc["steps"]]
        self.assertEqual(steps[0], "勾选第 1 条记录的第 1 个核查项")
        self.assertEqual(steps[1], "检查：所有记录的核查状态应为「核查中」")
        self.assertEqual(steps[3], "检查：所有记录的核查状态应为「已完成」")
        self.assertIn("必须包含「第 2 节前两段」", steps[4])

    def test_overrides_split_must_mention_unmatched_and_patch(self):
        cases = evals.cases_by_id()
        c07 = describe_case(cases["case07"])
        self.assertIn("类别改为「文字初稿」", c07["confirmation"]["summary"])
        self.assertIn("条款改为「归纳分析性内容撰写」", c07["confirmation"]["summary"])
        self.assertIn("理由或核查项里要提到「用途」",
                      " ".join(p["text"] for p in c07["expected"]["activities"][0]["points"]))
        self.assertIn("「需要背景或人工判断」", c07["title"])
        c06 = describe_case(cases["case06"])
        self.assertIn("1–2 项工作", c06["expected"]["count"]["text"])
        self.assertIn("第 1 项允许拆成多条", c06["expected"]["count"]["text"])
        self.assertEqual(c06["steps"][0]["text"], "勾选每条记录的全部核查项")
        c08 = describe_case(cases["case08"])
        self.assertIn("不能引用任何条款", " ".join(p["text"] for p in c08["expected"]["activities"][0]["points"]))
        self.assertIn("不含任何条款", " ".join(p["text"] for p in c08["after_confirm"]["points"]))
        c10 = describe_case(cases["case10"])
        self.assertIn("修改第 1 条记录：备注改为", c10["steps"][2]["text"])
        self.assertIn("不影响核查", c10["steps"][2]["text"])
        self.assertIn("采用范围改为", c10["steps"][3]["text"])
        self.assertIn("「待核查」", c10["steps"][3]["text"])
        c05 = describe_case(cases["case05"])
        self.assertEqual(c05["steps"][2]["text"], "取消勾选第 1 条记录的第 1 个核查项")

    def test_unknown_fields_fall_back_to_readable_lines(self):
        case = json.loads(json.dumps(evals.cases_by_id()["case01"]))
        case["owner"] = "张三"
        case["expected"]["activities"][0]["weight"] = 2
        case["review_steps"].append({"wait": {"seconds": 3}})
        case["review_steps"][0]["comment"] = ["a", "b"]
        desc = describe_case(case)
        self.assertIn("owner：张三", desc["extra"])
        self.assertIn("weight：2", [p["text"] for p in desc["expected"]["activities"][0]["points"]])
        self.assertEqual(desc["steps"][-1]["text"], "未知步骤（wait：seconds：3）")
        self.assertIn("comment：a、b", desc["steps"][0]["text"])
        text = "\n".join(_texts(desc))
        self.assertNotRegex(text, r'[{}]|":')

    def test_broken_specs_do_not_crash(self):
        self.assertIsNone(describe_case(None))
        for case in ({}, {"expected": [], "confirmation": "x", "review_steps": [1, "y"]},
                     {"expected": {"activities": [{}]}, "confirmation": {"adopt": [{"activity": 5}]},
                      "expected_after_confirm": {"records": [{"activity": 0}]}}):
            with self.subTest(case=case):
                self.assertIsNotNone(describe_case(case))
                self.assertIsNotNone(compare(case, {}))

    def test_short_name_and_humanize(self):
        self.assertEqual(short_name(["文獻", "文献", "對比", "对比", "5 篇"]), "文献对比")
        self.assertEqual(short_name(["德文", "德语", "翻译"]), "德文翻译")
        self.assertEqual(short_name([]), "（未给关键词）")
        self.assertEqual(humanize("['pending']，期望 in_progress"), "「待核查」，期望「核查中」")


class CompareRunTests(SimpleTestCase):
    def test_points_are_marked_from_checks(self):
        case = evals.cases_by_id()["case02"]
        result = {
            "checks": [
                {"name": "analysis.valid", "ok": True},
                {"name": "activity_count", "ok": True},
                {"name": "activity[0].found", "ok": True},
                {"name": "activity[0]->0.work_type", "ok": True},
                {"name": "activity[0]->0.forbidden_rules", "ok": False,
                 "detail": "錯引禁止條款 ['writing.polishing']"},
                {"name": "activity[1].found", "ok": False, "detail": "漏項"},
                {"name": "activity[1].work_type", "ok": False, "detail": "漏項"},
            ],
            "activities": [{"work_summary": "文献对比", "work_type": "literature_review",
                            "mapping_status": "matched",
                            "matched_rule_ids": ["research.lit_comparison", "writing.polishing"],
                            "reason": "r", "review_items": [{"text": "核对"}]}],
            "alignment": {"0": [0]},
        }
        view = compare(case, result)
        lit, polish = view["rows"]
        states = {p["kind"]: p["state"] for p in lit["expected"]["points"]}
        self.assertTrue(states["work_type"])
        self.assertFalse(states["forbidden"])
        self.assertIsNone(states["mapping_status"])
        self.assertEqual([r["kind"] for r in lit["actual"][0]["rules"]], ["required", "forbidden"])
        self.assertEqual(lit["actual"][0]["rules"][1]["title"], "润色加工")
        self.assertFalse(polish["found"]["state"])
        self.assertEqual(polish["actual"], [])
        self.assertFalse(view["confirm_ran"])
        self.assertTrue(all(s["status_text"] == "未执行" for s in view["steps"]))
