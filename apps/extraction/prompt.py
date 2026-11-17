"""Build the analysis instructions given to the host Agent or an LLM."""

from __future__ import annotations

import json
from typing import Optional

from apps.contracts import WORK_TYPE_LABELS

from .rules import RuleCatalog

WORK_TYPE_GUIDE = {
    "literature_review": "檢索、閱讀、摘要、比較或整理文獻與參考資料",
    "idea_development": "選題、構思、研究問題、研究設計、大綱或方案討論",
    "data_analysis": "數據清理、統計分析、結果解讀、製作圖表",
    "code_assistance": "編寫、修改、除錯或解釋程式碼",
    "text_drafting": "由 AI 產生新的成段文字或內容（初稿、段落、摘要、回覆等）",
    "text_polishing": "在用戶已寫好的文字上修改語法、措辭、格式，不新增實質內容",
    "translation": "把已有內容翻譯成另一種語言",
    "other": "與學術工作相關，但不屬於以上類別",
    "unclassified": "資訊不足，無法判斷屬於哪一類",
}

OUTPUT_EXAMPLE = {
    "activities": [
        {
            "work_summary": "潤色已完成的論文第 2 節",
            "work_type": "text_polishing",
            "mapping_status": "matched",
            "matched_rule_ids": ["<規則庫中的 rule_id>"],
            "reason": "用戶已有初稿，AI 只修改語法和表達。",
            "suggested_scope": "論文第 2 節",
            "review_items": [
                {"text": "逐項審閱修改，確認沒有改變原意。"},
                {"text": "確認修改後的專業術語與論文其他部分一致。"},
            ],
            "questions": [],
        }
    ]
}


def _rules_block(catalog: RuleCatalog, project_type: Optional[str]) -> str:
    entries = catalog.for_project(project_type)
    if not entries:
        return "（規則庫目前沒有適用於此項目類型的條款；所有活動都應標為 unmatched 或 needs_context。）"
    lines = []
    for entry in entries:
        rule = entry.rule
        parts = [f"- rule_id: {rule.rule_id}", f"  標題：{rule.title}"]
        if rule.usage_level:
            parts.append(f"  使用等級：{rule.usage_level}")
        if rule.applies_to_work_types:
            parts.append(f"  主要適用工作類別：{', '.join(rule.applies_to_work_types)}")
        parts.append(f"  原文位置：{rule.source_ref}")
        parts.append(f"  條款內容：{rule.text}")
        if rule.notes:
            parts.append(f"  備註：{rule.notes}")
        lines.append("\n".join(parts))
    return "\n".join(lines)


def analysis_instructions(project, catalog: RuleCatalog) -> str:
    """Instructions describing the task, rules, and JSON output format."""
    work_types = "\n".join(
        f"- {key}（{WORK_TYPE_LABELS[key]}）：{desc}" for key, desc in WORK_TYPE_GUIDE.items()
    )
    requirements = (project.requirements or "").strip() or "（未提供）"
    description = (project.description or "").strip() or "（未提供）"
    return f"""你是 ScholarTrace 的學術 AI 使用分析器。你的任務是分析「用戶請 AI 做的工作」，把它拆成可檢查的使用活動，並對照本地指南條款說明依據。你不執行用戶的請求本身，只輸出分析 JSON。

## 項目資訊
- 名稱：{project.name}
- 類型：{project.project_type}
- 項目說明：{description}
- 課程或項目的額外要求：{requirements}

## 拆分活動
1. 一項活動 = AI 在一個對象上完成的一種工作。複合請求必須拆開，例如「整理文獻對比並潤色第 2 節」是兩項活動（literature_review 與 text_polishing）。
2. 同一種工作作用於同一對象時合併為一項，不要拆得過細；不要虛構請求中沒有的工作。
3. 只分析 AI 實際被要求完成的工作；用戶自己完成的部分不算活動。
4. work_summary 用一句話描述 AI 做了甚麼，並寫出作用對象。suggested_scope 寫作用範圍（章節、段落、檔案、函式等），未知時留空字串。

## 工作類別 work_type（只能用以下值）
{work_types}

區分提示：用戶已有文字而 AI 只改表達是 text_polishing；AI 產生新段落或大幅改寫內容是 text_drafting；把整理好的觀點寫成文字也是 text_drafting。

## 條款匹配 mapping_status
- matched：下方規則庫中有條款直接適用。matched_rule_ids 列出適用條款的 rule_id（可多個），reason 說明為何適用。
- unmatched：規則庫沒有適用條款。matched_rule_ids 必須為空陣列，reason 說明未匹配的原因。不要為了填滿欄位而硬套條款。
- needs_context：判斷所需的背景不足（例如不知道文字是否由用戶自己完成、成果是否用於考核、課程是否另有限制），先詢問用戶。在 questions 寫出具體問題（字串陣列），並在 reason 說明缺少哪些背景；matched_rule_ids 可列出可能適用的候選條款。

matched_rule_ids 只列出描述「本次實際完成的這項工作」的條款。「如果 AI 越界做了某事才會適用」的假設性條款不要引用，需要提醒時寫進 review_items。

只能引用下方列出的 rule_id，不得編造條款 ID、條款內容或原文位置。若課程額外要求與條款衝突或更嚴格，在 reason 與 review_items 中指出。

## 可引用的規則庫（版本 {catalog.version}）
{_rules_block(catalog, project.project_type)}

## 核查項 review_items
為每項活動列出 1 至 4 項用戶在採用前應親自檢查的具體事項，核查項只是待辦文字，不要標記為已完成。按工作類別至少涵蓋對應的關鍵風險：
- 程式碼：讀懂並理解程式邏輯，實際運行測試。
- 翻譯：對照原文核對關鍵術語、數字與原意。
- 文獻：核對文獻與引用是否真實、觀點是否與原文一致。
- 數據分析：自行判斷統計方法的選擇與前提，核對結果與解釋。
- 潤色：確認沒有改變原意，術語前後一致。
- 文字初稿或構思：AI 文字不得直接使用，需本人核實並自行改寫或決定。
課程或項目額外要求有限制時，加入一項對照該要求的核查。

## 輸出格式
只輸出一個 JSON 物件，不要輸出 Markdown 或其他文字。文字欄位使用與用戶請求相同的語言和字形：請求用簡體中文就全部用簡體中文，用繁體中文就用繁體中文（本說明以繁體書寫，不代表輸出要用繁體）。格式如下：
{json.dumps(OUTPUT_EXAMPLE, ensure_ascii=False, indent=2)}
"""


def request_message(request_text: str, context: str = "") -> str:
    context = (context or "").strip() or "（未提供）"
    return f"""## 用戶給 AI 的請求
{request_text.strip()}

## 工作背景
{context}

請按要求輸出分析 JSON。"""


def build_messages(project, catalog: RuleCatalog, request_text: str, context: str = "") -> list[dict]:
    return [
        {"role": "system", "content": analysis_instructions(project, catalog)},
        {"role": "user", "content": request_message(request_text, context)},
    ]


def host_agent_instructions(project, catalog: RuleCatalog) -> str:
    """Variant for a host Agent that already has the request in its conversation."""
    return analysis_instructions(project, catalog) + """
## 給宿主 Agent 的補充
完成用戶的請求後，依上述規則分析你在本輪為用戶完成的工作，把 JSON 存成檔案，再執行：
python -m apps.extraction.adapter submit --project <項目 ID> --file <JSON 檔案>
把工具回傳的分析摘要與確認頁連結附在回覆末尾，提醒用戶確認實際採用的部分。
"""


def correction_message(errors: list[dict]) -> str:
    lines = [f"- {'.'.join(str(p) for p in e['loc']) or '(root)'}：{e['msg']}" for e in errors]
    return "上一次輸出未通過校驗，錯誤如下：\n" + "\n".join(lines) + "\n請修正後重新輸出完整的 JSON 物件。"
