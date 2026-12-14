"""Browsing the active catalogue is read-only and does not require a project."""

from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings

from apps.extraction.rules import RuleCatalog, load_catalog


FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


@override_settings(SCHOLAR_TRACE_RULES_DIR=FIXTURES / "rules")
class RuleCataloguePageTests(SimpleTestCase):
    url = "/ui/rules/"

    def ids(self, response):
        return {row["rule"].rule_id for row in response.context["rows"]}

    def test_all_configured_rules_are_browsable_without_a_project_or_database(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.ids(response), {
            "test.literature", "test.polishing", "test.drafting", "test.code",
        })
        self.assertEqual(response.context["total"], 4)
        self.assertContains(response, 'href="/ui/rules/" aria-current="page"')
        self.assertContains(response, "test-2026")
        self.assertContains(response, 'href="https://example.invalid/guide.pdf"')
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_combined_filters_include_only_applicable_rules(self):
        filters = {"project_type": "thesis", "work_type": "text_drafting", "usage_level": "禁止"}
        response = self.client.get(self.url, filters)
        self.assertEqual(self.ids(response), {"test.drafting"})
        filters["project_type"] = "paper"
        response = self.client.get(self.url, filters)
        self.assertEqual(self.ids(response), set())
        self.assertContains(response, "没有符合条件的条款")
        self.assertContains(response, "查看全部条款")

    def test_keyword_search_handles_both_chinese_scripts_and_rule_text(self):
        for keyword in ("语言润色", "語言潤色", "test.polishing", "須說明範圍"):
            with self.subTest(keyword=keyword):
                self.assertEqual(self.ids(self.client.get(self.url, {"q": keyword})), {"test.polishing"})

    def test_display_language_does_not_rewrite_original_rule_text(self):
        original = load_catalog().get("test.literature").rule.text
        for script, heading in (("hans", "指南条款"), ("hant", "指南條款")):
            with self.subTest(script=script):
                self.client.cookies["st_script"] = script
                response = self.client.get(self.url)
                self.assertContains(response, f"<h1>{heading}</h1>")
                self.assertContains(response, original)

    def test_empty_catalogue_has_an_explicit_empty_state(self):
        with mock.patch("apps.presentation.rule_pages.load_catalog", return_value=RuleCatalog()):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "目前没有启用的条款")

    @override_settings(SCHOLAR_TRACE_RULES_DIR=Path(__file__).resolve().parents[2] / "rules")
    def test_current_principles_are_plain_rules_without_an_extra_usage_grade(self):
        response = self.client.get(self.url, {"q": "principle."})
        self.assertEqual(response.context["principle_count"], 5)
        self.assertEqual(len(response.context["rows"]), 5)
        self.assertTrue(all(row["is_principle"] for row in response.context["rows"]))
        self.assertContains(response, '<span class="badge">规则</span>', count=5)
        self.assertNotContains(response, "未分级")
        self.assertEqual(len(response.context["level_choices"]), 6)
        response = self.client.get(self.url, {"q": "research.translation"})
        self.assertEqual(self.ids(response), {"research.translation"})
        self.assertContains(response, "适度使用")
        self.assertContains(response, "规则整理说明（非指南原文）")
