"""Validator tolerance for common model formatting slips."""

from pathlib import Path

from django.test import SimpleTestCase

from apps.extraction import rules
from apps.extraction.validator import AnalysisError, validate_analysis

RULES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "rules"


def analysis(questions):
    return {"activities": [{
        "work_summary": "寫一段介紹", "work_type": "text_drafting",
        "mapping_status": "needs_context", "matched_rule_ids": [], "reason": "用途不明",
        "questions": questions,
    }]}


class QuestionCoercionTests(SimpleTestCase):
    def setUp(self):
        self.catalog = rules.load_catalog(RULES_DIR)

    def test_question_objects_become_strings(self):
        raw = analysis([{"text": "用於作業還是論文？"}, {"question": "有沒有筆記？"}, "其他？"])
        result = validate_analysis(raw, self.catalog, "paper")
        self.assertEqual(result.activities[0].questions, ["用於作業還是論文？", "有沒有筆記？", "其他？"])
        self.assertEqual(raw["activities"][0]["questions"][0], {"text": "用於作業還是論文？"})

    def test_unusable_question_objects_still_fail(self):
        with self.assertRaises(AnalysisError):
            validate_analysis(analysis([{"a": 1, "b": 2}]), self.catalog, "paper")
