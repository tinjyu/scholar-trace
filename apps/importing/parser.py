"""Read text-based chat exports. Uploaded HTML and archives are never executed."""

import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import PurePosixPath


MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_EXPANDED_BYTES = 20 * 1024 * 1024
MAX_MESSAGES = 10000
MAX_ARCHIVE_FILES = 200
SUPPORTED = {".txt", ".md", ".markdown", ".html", ".htm", ".json", ".jsonl"}
ROLE_NAMES = {
    "user": "user", "human": "user", "you": "user", "用户": "user", "用戶": "user", "我": "user",
    "assistant": "assistant", "ai": "assistant", "chatgpt": "assistant", "gpt": "assistant",
    "claude": "assistant", "gemini": "assistant", "codex": "assistant", "助手": "assistant", "助理": "assistant",
    "system": "system", "developer": "system", "tool": "tool",
}


class ImportFormatError(ValueError):
    pass


@dataclass
class Conversation:
    title: str
    messages: list[dict]
    source_file: str = ""
    source_tool: str = ""
    source_model: str = ""
    external_id: str = ""
    notes: list[str] = field(default_factory=list)


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def conversation_digest(conversation: Conversation) -> str:
    return digest([{k: m.get(k, "") for k in ("role", "content", "timestamp")} for m in conversation.messages])


def _text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (_text(part) for part in value)))
    if isinstance(value, dict):
        for key in ("text", "parts", "content"):
            if key in value:
                return _text(value[key])
    return ""


def _timestamp(value) -> str:
    if value in (None, ""):
        return ""
    try:
        if isinstance(value, (float, int)):
            return datetime.fromtimestamp(value, timezone.utc).isoformat()
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).isoformat()
    except (ValueError, OverflowError, OSError, TypeError):
        return ""


def _normalise_messages(items: list) -> list[dict]:
    messages = []
    for item in items:
        if not isinstance(item, dict):
            continue
        author = item.get("author") or {}
        if not isinstance(author, dict):
            author = {}
        role = str(item.get("role") or item.get("sender") or author.get("role") or "unknown").lower()
        content = _text(item.get("content", item.get("text", item.get("message", "")))).strip()
        if not content:
            continue
        metadata = item.get("metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        messages.append({
            "id": f"m{len(messages) + 1}", "role": ROLE_NAMES.get(role, "unknown"), "content": content,
            "timestamp": _timestamp(item.get("create_time", item.get("created_at", item.get("timestamp")))),
            "external_id": str(item.get("id") or item.get("uuid") or "")[:512],
            "model": str(item.get("model") or metadata.get("model_slug") or "")[:200],
        })
        if len(messages) > MAX_MESSAGES:
            raise ImportFormatError(f"单次导入最多支持 {MAX_MESSAGES} 条消息，请按会话分开导出。")
    return messages


_ROLE_LINE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*\*)?(" + "|".join(re.escape(k) for k in ROLE_NAMES) +
    r")(?:\*\*)?\s*(?:[:：](?:\*\*)?\s*(.*)|$)", re.IGNORECASE,
)


def parse_text(text: str, title: str) -> Conversation:
    items, lines, role, fenced = [], [], "unknown", False
    for line in text.splitlines():
        match = None if fenced else _ROLE_LINE.match(line)
        if match:
            if "\n".join(lines).strip():
                items.append({"role": role, "content": "\n".join(lines)})
            role, lines = ROLE_NAMES[match[1].lower()], [match[2] or ""]
        else:
            lines.append(line)
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
    if "\n".join(lines).strip():
        items.append({"role": role, "content": "\n".join(lines)})
    messages = _normalise_messages(items)
    notes = [] if any(m["role"] != "unknown" for m in messages) else ["未识别说话人标记，将保留原文，由模型结合上下文识别问答。"]
    return Conversation(title[:200], messages, notes=notes)


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.hidden += 1
        if not self.hidden and tag in ("p", "div", "br", "li", "section", "article", "h1", "h2", "h3", "pre"):
            self.parts.append("\n")
        role = dict(attrs).get("data-message-author-role", "").lower()
        if not self.hidden and role in ROLE_NAMES:
            self.parts.append(f"\n{role}: ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.hidden = max(0, self.hidden - 1)
        if not self.hidden and tag in ("p", "div", "li", "section", "article", "pre"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _mapping_messages(data: dict) -> tuple[list, list[str]]:
    mapping = data["mapping"]
    current = data.get("current_node")
    notes = []
    if current not in mapping:
        leaves = [key for key, value in mapping.items() if isinstance(value, dict) and not value.get("children")]
        if not leaves:
            raise ImportFormatError("会话树缺少可读取的分支。")
        current = max(leaves, key=lambda k: str((mapping[k].get("message") or {}).get("create_time") or ""))
        notes.append("会话没有标记当前分支，已读取最后一个分支，请在预览中核对。")
    chain, seen = [], set()
    while current is not None:
        if current in seen or current not in mapping:
            raise ImportFormatError("会话分支存在循环或缺失的父消息。")
        seen.add(current)
        node = mapping[current]
        if not isinstance(node, dict):
            raise ImportFormatError("会话树节点格式无效。")
        message = node.get("message")
        metadata = message.get("metadata") if isinstance(message, dict) else None
        if isinstance(message, dict) and not (isinstance(metadata, dict) and metadata.get("is_visually_hidden_from_conversation")):
            chain.append(message)
        current = node.get("parent")
    if len(seen) < len(mapping):
        notes.append("此会话含有分支，仅导入所选分支，未混合其他回答版本。")
    return list(reversed(chain)), notes


def parse_json(data, title: str) -> list[Conversation]:
    if not data:
        return []
    notes = []
    if isinstance(data, dict):
        export_notes = data.get("export_notes", [])
        if isinstance(export_notes, str):
            export_notes = [export_notes]
        if isinstance(export_notes, list):
            notes = ["导出说明：" + note.strip() for note in export_notes if isinstance(note, str) and note.strip()]
        name = str(data.get("title") or data.get("name") or title)
        items = None
        if isinstance(data.get("mapping"), dict):
            items, branch_notes = _mapping_messages(data)
            notes.extend(branch_notes)
        else:
            for key in ("messages", "chat_messages", "turns"):
                if isinstance(data.get(key), list):
                    items = data[key]
                    break
        if items is not None:
            normalised = _normalise_messages(items)
            models = list(dict.fromkeys(m["model"] for m in normalised if m["role"] == "assistant" and m["model"]))
            return [Conversation(name[:200], normalised,
                                 source_tool=str(data.get("source") or "")[:120],
                                 source_model=str(data.get("model") or " / ".join(models))[:200],
                                 external_id=str(data.get("id") or data.get("uuid") or "")[:512], notes=notes)]
        for key in ("conversations", "chats", "sessions"):
            if isinstance(data.get(key), list):
                conversations = [c for i, child in enumerate(data[key]) for c in parse_json(child, f"{title} · {i + 1}")]
                for conversation in conversations:
                    conversation.notes = notes + conversation.notes
                return conversations
    elif isinstance(data, list):
        # JSONL session logs often wrap ordinary messages in response_item payloads.
        wrapped = [item["payload"] for item in data if isinstance(item, dict)
                   and item.get("type") == "response_item" and isinstance(item.get("payload"), dict)
                   and item["payload"].get("type") == "message"]
        if wrapped:
            return [Conversation(title[:200], _normalise_messages(wrapped))]
        if data and all(isinstance(item, dict) and ("role" in item or "sender" in item) for item in data):
            return [Conversation(title[:200], _normalise_messages(data))]
        if data and any(isinstance(item, dict) and any(k in item for k in ("mapping", "messages", "chat_messages", "turns")) for item in data):
            return [c for i, child in enumerate(data) for c in parse_json(child, f"{title} · {i + 1}")]
    # Unknown applications can still export useful text inside a different JSON schema.
    conversation = parse_text(json.dumps(data, ensure_ascii=False, indent=2), title)
    conversation.notes = notes + ["JSON 结构未匹配内置格式，已按原文保留；请核对预览后再分析。"]
    return [conversation]


def _decode(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16" if content.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8", "gb18030"):
        try:
            text = content.decode(encoding)
            if "\x00" not in text:
                return text
        except UnicodeError:
            continue
    raise ImportFormatError("无法读取文字编码，请导出 UTF-8 的 TXT、Markdown、HTML 或 JSON 文件。")


def parse_file(filename: str, content: bytes) -> tuple[list[Conversation], list[str]]:
    name = PurePosixPath(filename.replace("\\", "/")).name
    suffix = PurePosixPath(name).suffix.lower()
    if len(content) > MAX_UPLOAD_BYTES:
        raise ImportFormatError("单个上传文件不能超过 10 MiB。")
    if suffix == ".zip":
        try:
            archive = zipfile.ZipFile(io.BytesIO(content))
            with archive:
                entries = [e for e in archive.infolist() if not e.is_dir()]
                conversations, notes = [], []
                supported = [e for e in entries if PurePosixPath(e.filename).suffix.lower() in SUPPORTED
                             and not e.filename.startswith("__MACOSX/")]
                preferred = [e for e in supported if PurePosixPath(e.filename).name.lower() in
                             ("conversations.json", "conversations.jsonl")]
                if preferred:
                    supported = preferred
                    notes.append("已找到 conversations 聊天资料，优先读取它并略过附件及重复的 HTML 页面。")
                if len(supported) > MAX_ARCHIVE_FILES or sum(e.file_size for e in supported) > MAX_EXPANDED_BYTES:
                    raise ImportFormatError("ZIP 中的聊天文件数量或解压后的文字量超过限制，请按会话分开导出。")
                # Some exporters include both representations of the same transcript.
                stems_with_json = {str(PurePosixPath(e.filename).with_suffix("")) for e in supported
                                   if PurePosixPath(e.filename).suffix.lower() in (".json", ".jsonl")}
                for entry in supported:
                    if (PurePosixPath(entry.filename).suffix.lower() in (".html", ".htm")
                            and str(PurePosixPath(entry.filename).with_suffix("")) in stems_with_json):
                        notes.append(f"{entry.filename} 已有对应 JSON，优先读取结构化内容。")
                        continue
                    try:
                        parsed, warnings = parse_file(entry.filename, archive.read(entry))
                    except ImportFormatError as exc:
                        notes.append(f"未读取 {PurePosixPath(entry.filename).name}：{exc}")
                        continue
                    conversations.extend(parsed)
                    notes.extend(warnings)
                if not conversations:
                    raise ImportFormatError("ZIP 中没有可读取的 TXT、Markdown、HTML、JSON 或 JSONL 聊天记录。")
                return _deduplicate(conversations, notes)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
            raise ImportFormatError("无法读取这个 ZIP，请检查文件是否完整、是否加密。") from exc
    if suffix not in SUPPORTED:
        raise ImportFormatError("支持 TXT、Markdown、HTML、JSON、JSONL 或 ZIP；请将其他格式导出为文字文件。")
    text = _decode(content)
    try:
        if suffix == ".json":
            conversations = parse_json(json.loads(text), PurePosixPath(name).stem)
        elif suffix == ".jsonl":
            conversations = parse_json([json.loads(line) for line in text.splitlines() if line.strip()], PurePosixPath(name).stem)
        else:
            if suffix in (".html", ".htm"):
                parser = _HTMLText()
                parser.feed(text)
                text = "".join(parser.parts)
            conversations = [parse_text(text, PurePosixPath(name).stem)]
    except ImportFormatError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise ImportFormatError("JSON 内容无效或嵌套过深，请重新导出或改用 TXT／Markdown。") from exc
    for conversation in conversations:
        conversation.source_file = name
    return _deduplicate(conversations, [])


def _deduplicate(conversations, notes):
    unique, seen = [], set()
    for conversation in conversations:
        if not conversation.messages:
            notes.append(f"已跳过空会话：{conversation.title}")
            continue
        fingerprint = conversation_digest(conversation)
        if fingerprint in seen:
            notes.append(f"已跳过重复会话：{conversation.title}")
            continue
        seen.add(fingerprint)
        unique.append(conversation)
    if not unique:
        raise ImportFormatError("文件中没有可分析的聊天文字。")
    if sum(len(c.messages) for c in unique) > MAX_MESSAGES:
        raise ImportFormatError(f"单次导入最多支持 {MAX_MESSAGES} 条消息。")
    return unique, notes


def make_chunks(messages: list[dict], max_chars: int = 12000) -> list[dict]:
    """Keep question/answer turns together, with bounded preceding context."""
    turns, current = [], []
    for message in messages:
        if message["role"] == "user" and current:
            turns.append(current)
            current = []
        # Even one long answer is split without dropping its source identity.
        text = message["content"]
        for offset in range(0, len(text), max_chars):
            part = {**message, "content": text[offset:offset + max_chars], "source_id": message["id"]}
            if len(text) > max_chars:
                part["id"] = f"{message['id']}.p{offset // max_chars + 1}"
            current.append(part)
    if current:
        turns.append(current)
    chunks, current, size = [], [], 0
    for turn in turns:
        turn_size = sum(len(m["content"]) for m in turn)
        if turn_size <= max_chars:
            groups = [turn]
        else:
            groups, group, group_size = [], [], 0
            for message in turn:
                if group and group_size + len(message["content"]) > max_chars:
                    groups.append(group)
                    group, group_size = [], 0
                group.append(message)
                group_size += len(message["content"])
            if group:
                groups.append(group)
        for group in groups:
            count = sum(len(m["content"]) for m in group)
            if current and (size + count > max_chars or
                            (any(m["role"] == "user" for m in group) and
                             sum(m["role"] == "user" for m in current) >= 10)):
                chunks.append({"messages": current})
                current, size = [], 0
            current.extend(group)
            size += count
    if current:
        chunks.append({"messages": current})
    for index, chunk in enumerate(chunks):
        previous = chunks[index - 1]["messages"] if index else []
        chunk["context"] = [{**m, "content": m["content"][-1500:]} for m in previous[-2:]]
    return chunks
