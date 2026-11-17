"""Simplified/Traditional script switching: middleware and /ui/script."""

import html
from html.parser import HTMLParser

from django.test import SimpleTestCase, TestCase, override_settings

from apps.presentation.script_middleware import convert_html, mark_script
from apps.storage import service as storage
from apps.storage.models import ReviewItem, UsageRecord

from .test_views import FIXTURES, ViewTestCase


class FormReader(HTMLParser):
    """Collects the fields a browser would submit for the form holding action=<action>."""

    def __init__(self, action):
        super().__init__(convert_charrefs=True)
        self.action, self.forms, self.cur = action, [], None
        self.select = self.textarea = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.cur = {}
            self.forms.append(self.cur)
        elif self.cur is None:
            return
        elif tag == "input" and a.get("name"):
            if a.get("type") in ("radio", "checkbox") and "checked" not in a:
                return
            self.cur[a["name"]] = a.get("value", "")
        elif tag == "select":
            self.select = a.get("name")
        elif tag == "option" and self.select:
            if "selected" in a or self.select not in self.cur:
                self.cur[self.select] = a.get("value", "")
        elif tag == "textarea":
            self.textarea = a.get("name")
            self.cur[self.textarea] = ""

    def handle_endtag(self, tag):
        if tag == "select":
            self.select = None
        elif tag == "textarea":
            self.textarea = None

    def handle_data(self, data):
        if self.textarea:
            self.cur[self.textarea] += data

    def result(self):
        return next(f for f in self.forms if f.get("action") == self.action)


class ConvertHtmlTests(SimpleTestCase):
    PAGE = (
        '<html lang="zh"><body><p title="软件">软件</p>'
        '<input value="软件" placeholder="搜索项目" class="软件" data-x="软件" data-confirm="确定删除？">'
        '<a href="/ui/软件?q=项目">项目</a><textarea name="n" placeholder="请输入">软件\n</textarea>'
        '<script>var s = "软件";</script><style>.软件{}</style><pre>软件</pre><code>软件</code>'
        '<!-- 软件 --></body></html>')

    def test_hant_converts_text_and_display_attributes_only(self):
        out = convert_html(self.PAGE, "hant")
        self.assertIn("<p title=\"軟件\">軟件</p>", out)
        self.assertIn('placeholder="搜索項目"', out)
        self.assertIn('data-confirm="確定刪除？"', out)
        self.assertIn('placeholder="請輸入"', out)
        for untouched in ('value="软件"', 'class="软件"', 'data-x="软件"', 'href="/ui/软件?q=项目"',
                          ">软件\n</textarea>", 'var s = "软件";', ".软件{}", "<pre>软件</pre>",
                          "<code>软件</code>", "<!-- 软件 -->"):
            self.assertIn(untouched, out)

    def test_hant_uses_glyph_conversion_without_taiwan_vocabulary(self):
        out = convert_html("<p>项目 类型 文件 代码 记录 核查 数据 后续 发布 只有</p>", "hant")
        self.assertEqual(out, "<p>項目 類型 文件 代碼 記錄 核查 數據 後續 發布 只有</p>")

    def test_hans_converts_leftover_traditional_text(self):
        out = convert_html('<p>書</p><input value="書"><script>"書"</script>', "hans")
        self.assertEqual(out, '<p>书</p><input value="書"><script>"書"</script>')

    def test_mark_script_sets_and_replaces_attribute(self):
        self.assertIn('<html lang="zh" data-script="hant">', mark_script('<html lang="zh">', "hant"))
        self.assertEqual(mark_script('<html data-script="hans" lang="zh">', "hant"),
                         '<html lang="zh" data-script="hant">')


@override_settings(SCHOLAR_TRACE_RULES_DIR=FIXTURES / "rules")
class MiddlewareTests(ViewTestCase):
    def test_default_is_simplified_and_marked(self):
        page = self.client.get("/ui/projects/").content.decode()
        self.assertIn('data-script="hans"', page)
        self.assertIn("项目", page)
        self.assertNotIn("項目", page)

    def test_hant_page_text_is_traditional(self):
        self.client.cookies["st_script"] = "hant"
        response = self.client.get("/ui/projects/")
        page = response.content.decode()
        self.assertIn('data-script="hant"', page)
        self.assertIn("項目", page)
        self.assertNotIn("项目", page)
        self.assertIn("Cookie", response["Vary"])

    def test_invalid_cookie_falls_back_to_simplified(self):
        self.client.cookies["st_script"] = "bogus"
        self.assertIn('data-script="hans"', self.client.get("/ui/projects/").content.decode())

    def test_attributes_textarea_and_script_unchanged_in_hant(self):
        self.client.cookies["st_script"] = "hant"
        _, data = self.confirm_polishing()
        record = UsageRecord.objects.get()
        record.note = "备注里的软件"
        record.save()
        page = self.client.get(f"/ui/records/{data['id']}/").content.decode()
        self.assertIn(f'value="{html.escape(record.adopted_scope)}"', page)
        self.assertIn("备注里的软件", page)  # textarea content kept as stored
        self.assertIn('data-confirm="確定刪除這條記錄？', page)  # display attribute converted
        self.assertIn('"close": "关闭"', page)  # <script> JSON untouched (app.js has DICT)

    def test_json_api_is_not_converted(self):
        self.client.cookies["st_script"] = "hant"
        response = self.send("post", "/projects", {"name": " "})
        self.assertEqual(response.status_code, 400)
        self.assertIn("字段校验失败", response.json()["message"])
        names = [p["name"] for p in self.client.get("/projects").json()["projects"]]
        self.assertEqual(names, ["計算機倫理論文"])

    def test_markdown_download_is_not_converted(self):
        self.client.cookies["st_script"] = "hant"
        self.confirm_polishing()
        body = self.client.get(f"/projects/{self.project.id}/export?format=markdown").content.decode()
        self.assertIn("AI 使用说明", body)

    def test_static_files_are_not_converted(self):
        self.client.cookies["st_script"] = "hant"
        from django.contrib.staticfiles import finders
        path = finders.find("presentation/app.js")
        self.assertIn("已检查", open(path, encoding="utf8").read())

    def test_hant_resubmitting_edit_form_changes_nothing(self):
        _, data = self.confirm_polishing()
        url = f"/ui/records/{data['id']}/"
        item = data["review_items"][0]["id"]
        self.send("patch", f"/records/{data['id']}/review-items/{item}", {"expected_version": 1, "checked": True})
        self.client.cookies["st_script"] = "hant"
        page = self.client.get(url).content.decode()
        self.assertIn("項目", page)  # really rendered as Traditional
        reader = FormReader("edit")
        reader.feed(page)
        form = next(f for f in reader.forms if f.get("action") == "edit")
        form = {k: v for k, v in form.items() if k != "csrfmiddlewaretoken"}
        before = UsageRecord.objects.get()
        version = before.version
        progress = storage.review_progress(storage.get_record_detail(before.id))
        response = self.client.post(url, form)
        self.assertRedirects(response, f"{url}?msg=record_saved", fetch_redirect_response=False)
        record = UsageRecord.objects.get()
        self.assertEqual(record.version, version)
        self.assertEqual((record.work_summary, record.adopted_scope, record.reason),
                         (before.work_summary, before.adopted_scope, before.reason))
        self.assertTrue(ReviewItem.objects.filter(checked=True).exists())
        self.assertEqual(storage.review_progress(storage.get_record_detail(record.id)), progress)
        self.assertEqual(progress["checked"], 1)


class SwitchEndpointTests(TestCase):
    def test_sets_cookie_and_redirects_to_next(self):
        response = self.client.get("/ui/script", {"to": "hant", "next": "/ui/projects/"})
        self.assertRedirects(response, "/ui/projects/", fetch_redirect_response=False)
        cookie = response.cookies["st_script"]
        self.assertEqual(cookie.value, "hant")
        self.assertEqual(cookie["max-age"], 365 * 24 * 3600)
        self.assertEqual(cookie["samesite"], "Lax")

    def test_falls_back_to_referer_then_ui(self):
        response = self.client.get("/ui/script?to=hans", HTTP_REFERER="http://testserver/ui/evals/")
        self.assertEqual(response["Location"], "http://testserver/ui/evals/")
        self.assertEqual(self.client.get("/ui/script?to=hans")["Location"], "/ui/")

    def test_external_targets_are_blocked(self):
        for bad in ("https://evil.example/", "//evil.example/x", "/\\evil.example", "javascript:alert(1)"):
            response = self.client.get("/ui/script", {"to": "hant", "next": bad})
            self.assertEqual(response["Location"], "/ui/", bad)
        response = self.client.get("/ui/script?to=hant", HTTP_REFERER="https://evil.example/a")
        self.assertEqual(response["Location"], "/ui/")

    def test_rejects_unknown_script(self):
        response = self.client.get("/ui/script?to=klingon")
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("st_script", response.cookies)
