"""Tests for the adapter's offline ``rules`` subcommand."""

import io
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from apps.extraction import adapter

RULES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "rules"


class AdapterRulesTests(SimpleTestCase):
    def run_rules(self, *argv):
        stdout = io.StringIO()
        with mock.patch.object(adapter, "request") as call, redirect_stdout(stdout):
            code = adapter.main(["rules", "--rules-dir", str(RULES_DIR), *argv])
        call.assert_not_called()
        return code, stdout.getvalue()

    def rule_ids(self, out):
        return [line.split("\t")[0] for line in out.splitlines()
                if line and not line.startswith(("#", " "))]

    def test_lists_all_rules_with_version(self):
        code, out = self.run_rules()
        self.assertEqual(code, 0)
        self.assertIn("test-guide@test-2026", out)
        self.assertEqual(self.rule_ids(out),
                         ["test.literature", "test.polishing", "test.drafting", "test.code"])
        self.assertIn("test.polishing\t需標註\t語言潤色\ttext_polishing,translation\t全部", out)

    def test_project_type_filter(self):
        _, out = self.run_rules("--project-type", "paper")
        self.assertNotIn("test.drafting", self.rule_ids(out))
        _, out = self.run_rules("--project-type", "thesis")
        self.assertIn("test.drafting", self.rule_ids(out))

    def test_full_prints_source_and_text(self):
        _, out = self.run_rules("--full")
        self.assertIn("原文位置：測試第 3 條", out)
        self.assertIn("條款內容：測試條款：不得由 AI 直接產生學位論文核心章節。", out)
        self.assertIn("備註：僅學位論文", out)
        _, brief = self.run_rules()
        self.assertNotIn("條款內容", brief)

    def test_default_dir_is_repository_rules(self):
        self.assertEqual(adapter.DEFAULT_RULES_DIR,
                         Path(adapter.__file__).resolve().parents[2] / "rules")
        self.assertTrue(any(adapter.DEFAULT_RULES_DIR.glob("*.json")))
