import io
import json
import zipfile

from django.test import SimpleTestCase

from apps.importing import parser


class ConversationParserTests(SimpleTestCase):
    def parse(self, name, value):
        return parser.parse_file(name, value.encode("utf-8") if isinstance(value, str) else value)

    def test_one_transcript_preserves_many_turns_and_code(self):
        text = "User: 潤色摘要\nAssistant: 建議版本\n```text\nUser: 這是程式中的文字\n```\nUser: 翻譯一下\nAssistant: Translation"
        conversations, _ = self.parse("chat.md", text)
        messages = conversations[0].messages
        self.assertEqual([m["role"] for m in messages], ["user", "assistant", "user", "assistant"])
        self.assertIn("User: 這是程式中的文字", messages[1]["content"])

    def test_unknown_text_and_unknown_json_keep_original_content(self):
        for name, text in [("chat.txt", "A: 請解釋演算法\nB: 這個演算法……"),
                           ("chat.json", '{"history":{"query":"潤色", "reply":"修改版本"}}')]:
            with self.subTest(name=name):
                conversations, _ = self.parse(name, text)
                self.assertTrue(conversations[0].notes)
                self.assertIn("潤色" if name.endswith("json") else "演算法", conversations[0].messages[0]["content"])

    def test_json_messages_and_claude_style_content(self):
        payload = {"name": "研究", "chat_messages": [
            {"sender": "human", "text": "比較文獻", "created_at": "2026-11-01T10:00:00+08:00"},
            {"sender": "assistant", "content": [{"type": "text", "text": "對比結果"}]}]}
        conversations, _ = self.parse("export.json", json.dumps(payload))
        self.assertEqual(len(conversations[0].messages), 2)
        self.assertEqual(conversations[0].messages[1]["content"], "對比結果")
        self.assertIn("2026-11-01", conversations[0].messages[0]["timestamp"])

    def test_mapping_uses_current_branch_instead_of_sibling_answers(self):
        def node(parent, role, text, children=None):
            return {"parent": parent, "children": children or [],
                    "message": {"author": {"role": role}, "content": {"parts": [text]}}}
        payload = {"title": "分支", "current_node": "b", "mapping": {
            "root": {"parent": None, "children": ["u"], "message": None},
            "u": node("root", "user", "請潤色", ["a", "b"]),
            "a": node("u", "assistant", "舊答案"), "b": node("u", "assistant", "新答案"),
        }}
        conversations, _ = self.parse("export.json", json.dumps([payload]))
        self.assertEqual([m["content"] for m in conversations[0].messages], ["請潤色", "新答案"])
        self.assertTrue(conversations[0].notes)
        payload["mapping"]["u"]["parent"] = "b"
        with self.assertRaises(parser.ImportFormatError):
            self.parse("bad.json", json.dumps(payload))

    def test_jsonl_session_wrappers(self):
        messages = [{"type": "response_item", "payload": {"type": "message", "role": role,
                     "content": [{"type": "input_text", "text": text}]}}
                    for role, text in [("user", "請解釋程式"), ("assistant", "程式說明")]]
        conversations, _ = self.parse("session.jsonl", "\n".join(json.dumps(m) for m in messages))
        self.assertEqual([m["role"] for m in conversations[0].messages], ["user", "assistant"])

    def test_html_is_text_only_and_does_not_include_scripts(self):
        html = '<html><head><script>secret_script()</script></head><body><p>User: 潤色</p><p>Assistant: 修改版本 &amp; 建議</p></body></html>'
        conversations, _ = self.parse("chat.html", html)
        text = "\n".join(m["content"] for m in conversations[0].messages)
        self.assertNotIn("secret_script", text)
        self.assertIn("修改版本 & 建議", text)

    def test_zip_deduplicates_and_never_extracts_paths(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("../../chat.txt", "User: request\nAssistant: answer")
            archive.writestr("same.md", "User: request\nAssistant: answer")
            archive.writestr("ignored.png", b"image")
        conversations, notes = self.parse("export.zip", buffer.getvalue())
        self.assertEqual(len(conversations), 1)
        self.assertEqual(conversations[0].source_file, "chat.txt")
        self.assertTrue(any("重复" in note for note in notes))

    def test_empty_invalid_and_unsupported_inputs_have_readable_errors(self):
        for name, text in [("empty.txt", "  "), ("bad.json", "{broken}"), ("image.png", b"image"), ("bad.zip", b"broken")]:
            with self.subTest(name=name), self.assertRaises(parser.ImportFormatError):
                self.parse(name, text)

    def test_chunking_preserves_every_character_of_long_answers(self):
        conversations, _ = self.parse("long.txt", "User: 問題\nAssistant: " + "長回答" * 200 + "\nUser: 追問\nAssistant: 結論")
        original = conversations[0].messages
        chunks = parser.make_chunks(original, max_chars=100)
        restored = {}
        for chunk in chunks:
            self.assertLessEqual(sum(len(m["content"]) for m in chunk["messages"]), 100)
            for message in chunk["messages"]:
                restored[message["source_id"]] = restored.get(message["source_id"], "") + message["content"]
        self.assertEqual(restored, {m["id"]: m["content"] for m in original})
        self.assertTrue(chunks[1]["context"])

    def test_utf16_export(self):
        conversations, _ = self.parse("unicode.txt", "User: 問\nAssistant: 答".encode("utf-16"))
        self.assertEqual(len(conversations[0].messages), 2)

    def test_markdown_bold_roles_and_html_role_attributes(self):
        for name, value in [("chat.md", "**User:** 問題\n**Assistant:** 回答"),
                            ("chat.html", '<div data-message-author-role="user">問題</div><div data-message-author-role="assistant">回答</div>')]:
            conversations, _ = self.parse(name, value)
            self.assertEqual([m["role"] for m in conversations[0].messages], ["user", "assistant"])

    def test_zip_prefers_conversation_data_over_dynamic_html_and_profile(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("conversations.json", json.dumps([{"title": "聊天", "messages": [
                {"role": "user", "content": "問題"}, {"role": "assistant", "content": "回答"}]}]))
            archive.writestr("chat.html", '<script>renderConversation()</script>')
            archive.writestr("profile.json", '{"email":"not-a-chat@example.invalid"}')
        conversations, notes = self.parse("export.zip", buffer.getvalue())
        self.assertEqual(len(conversations), 1)
        self.assertEqual(conversations[0].title, "聊天")
        self.assertTrue(notes)

    def test_many_short_turns_are_split_without_losing_messages(self):
        text = "\n".join(f"User: 問題{i}\nAssistant: 回答{i}" for i in range(25))
        conversations, _ = self.parse("chat.txt", text)
        chunks = parser.make_chunks(conversations[0].messages)
        self.assertEqual(len(chunks), 3)
        self.assertEqual(sum(len(c["messages"]) for c in chunks), 50)
