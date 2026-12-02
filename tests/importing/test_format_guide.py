import json
from html.parser import HTMLParser
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase

from apps.importing.format_guide import AGENT_EXPORT_PROMPT, EXPORT_EXAMPLE_JSON
from apps.importing.parser import parse_file
from apps.importing.service import analyse_chunk
from apps.storage.models import ChatImport, Project, UsageRecord


class _PromptText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inside = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "textarea" and dict(attrs).get("id") == "agent-export-prompt":
            self.inside = True

    def handle_endtag(self, tag):
        if tag == "textarea":
            self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.parts.append(data)


class PortableFormatTests(SimpleTestCase):
    def test_example_is_readable_by_the_actual_importer(self):
        conversations, notes = parse_file("example.json", EXPORT_EXAMPLE_JSON.encode("utf-8"))
        self.assertEqual(len(conversations), 1)
        self.assertEqual([m["role"] for m in conversations[0].messages], ["user", "assistant"])
        self.assertEqual([m["timestamp"] for m in conversations[0].messages], ["", ""])
        self.assertEqual(notes, [])

    def test_partial_export_notes_survive_multiple_conversation_wrapper(self):
        first = json.loads(EXPORT_EXAMPLE_JSON)
        first["export_notes"] = ["Only the last ten visible messages were available."]
        first["messages"][0]["role"] = "unknown"
        second = json.loads(EXPORT_EXAMPLE_JSON)
        second["title"] = "Second conversation"
        content = json.dumps({"export_notes": ["Attachments were not readable."],
                              "conversations": [first, second]}).encode("utf-8")
        conversations, _ = parse_file("portable.json", content)
        self.assertEqual(len(conversations), 2)
        self.assertEqual(conversations[0].messages[0]["role"], "unknown")
        self.assertTrue(any("last ten" in note for note in conversations[0].notes))
        self.assertTrue(all(any("Attachments" in note for note in c.notes) for c in conversations))


class FormatGuidePageTests(TestCase):
    def setUp(self):
        self.project = Project.objects.create(name="Format guide test", project_type="paper")
        self.url = f"/ui/projects/{self.project.id}/import/"

    def test_copy_target_contains_the_complete_downloadable_prompt(self):
        # The copied textarea must survive HTML escaping and Chinese script conversion.
        self.client.cookies["st_script"] = "hant"
        page = self.client.get(self.url)
        self.assertContains(page, 'data-copy="#agent-export-prompt"')
        extracted = _PromptText()
        extracted.feed(page.content.decode("utf-8"))
        self.assertEqual("".join(extracted.parts), AGENT_EXPORT_PROMPT)
        downloaded = self.client.get(self.url, {"download": "instructions"})
        self.assertEqual(downloaded.content.decode("utf-8"), AGENT_EXPORT_PROMPT)
        self.assertIn("attachment", downloaded["Content-Disposition"])

    def test_downloaded_example_can_be_uploaded_and_partial_notes_are_visible(self):
        response = self.client.get(self.url, {"download": "example"})
        self.assertIn("application/json", response["Content-Type"])
        self.assertIn("attachment", response["Content-Disposition"])
        document = json.loads(response.content)
        document["export_notes"] = ["Partial history: earlier messages unavailable."]
        uploaded = SimpleUploadedFile("converted-chat.json", json.dumps(document).encode("utf-8"),
                                      content_type="application/json")
        result = self.client.post(self.url, {"transcript": uploaded})
        self.assertEqual(result.status_code, 302)
        preview = self.client.get(result.url)
        self.assertContains(preview, "Partial history: earlier messages unavailable.")
        batch = ChatImport.objects.get(project=self.project)
        self.assertEqual(len(batch.conversations.get().messages), 2)
        self.assertEqual(UsageRecord.objects.filter(project=self.project).count(), 0)
        model = mock.Mock(model="analysis-fixture-model")
        model.complete.return_value = '{"activities": []}'
        analyse_chunk(batch.conversations.get().chunks.get(), client=model)
        messages = model.complete.call_args.args[0]
        self.assertIn("Partial history: earlier messages unavailable.", messages[1]["content"])
