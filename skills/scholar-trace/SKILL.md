---
name: scholar-trace
description: 用戶請你完成學術相關工作時使用（論文、學位論文、課程作業或項目、文獻檢索整理與對比、研究構思、數據分析、研究或作業程式碼、學術文字撰寫潤色或翻譯、審稿回覆、報告簡報等）。完成工作後，把本輪 AI 工作拆成活動，對照本地 AI 使用指南條款分析，經 ScholarTrace 本地工具提交，並在回覆末尾附上分析與確認連結。與學術無關的請求不要使用。
---

# ScholarTrace：記錄學術工作中的 AI 使用

ScholarTrace 是在用戶本機運行的服務。你照常完成用戶的請求，再把本輪 AI 做的工作整理成一份分析 JSON，交給本地工具提交。服務校驗後產生候選記錄；用戶在確認頁勾選實際採用的部分，才會成為正式使用記錄。

以下指令都在 ScholarTrace 倉庫根目錄執行。服務位址預設 `http://127.0.0.1:8000`；若用戶或環境變數 `SCHOLAR_TRACE_URL` 指定了其他位址，在子命令前加 `--server <位址>`。

## 1. 何時使用

- 使用：用戶請你為論文、學位論文、課程作業、課程項目或其他研究工作做事，例如潤色或撰寫段落、整理或對比文獻、翻譯外文資料、討論研究問題或方案、分析數據、寫或除錯程式碼、整理審稿意見、做簡報。
- 不使用：與學術成果無關的請求（日常閒聊、個人事務、非學術程式開發）；或用戶明確表示不需要記錄。
- 每輪只分析**本輪**你為用戶完成的工作，不要把前幾輪已提交過的工作再提交一次。

## 2. 開始工作前

1. 確定項目。執行 `python -m apps.extraction.adapter projects`，輸出每行為 `項目 ID<TAB>項目類型<TAB>名稱`。
   - 只有一個項目，或用戶的話能清楚對應某個項目：直接使用。
   - 有多個項目而無法判斷：問用戶這次工作屬於哪個項目。
   - 沒有項目：請用戶開啟 `<服務位址>/ui/projects/` 建立項目（填寫類型與課程要求）後再提交；你照常完成工作。
2. 取得可引用的條款。按項目類型（`coursework`、`paper`、`thesis`、`other`）執行：

   ```bash
   python -m apps.extraction.adapter rules --project-type <項目類型>
   ```

   每行為 `rule_id<TAB>使用等級<TAB>標題<TAB>適用工作類別<TAB>適用項目類型`。需要條款原文與出處時加 `--full`。服務運行時也可執行 `python -m apps.extraction.adapter prompt --project <項目 ID>`，取得包含項目要求與完整條款的分析指令；其中的課程額外要求必須考慮。
3. 背景不足先問用戶。以下情況在動手前先提問，不要自行假設：
   - 不知道要處理的文字是否由用戶本人完成（決定是潤色還是代寫）。
   - 不知道成果是否用於考試、測驗、獨立考核，或課程是否另有 AI 使用限制。
   - 請求的某部分對應到「禁止使用」條款（例如代寫作業答案、撰寫論文核心觀點或結論、代寫參考文獻、列出審稿問題），或項目要求明確禁止。

   動手前先用 `rules` 輸出逐項判斷請求的每個部分。對到「禁止使用」的部分先**不要產出**，在回覆中引用條款標題與使用等級，問用戶是否確有需要、能否改為潤色用戶自己寫的文字等允許的做法；請求的其他部分照常完成並提交。沒有做的工作不要寫進分析 JSON。

   若缺少的背景只影響分類、不影響是否該做，可以先完成工作，並在分析中標為 `needs_context`、在 `questions` 寫出要問的問題。

## 3. 拆分活動

- 一項活動 = 你在**一個對象**上完成的**一種工作**。複合請求要拆開，例如「潤色論文第 2 節，順便整理三篇文獻的對比」是兩項活動：`text_polishing` 與 `literature_review`。
- 同一種工作作用於同一對象時合併為一項，不要拆得過細；不要加入請求中沒有、你也沒有做的工作。
- 用戶自己完成的部分不算活動。

工作類別 `work_type` 只能用以下值：

| 值 | 適用情況 |
| --- | --- |
| `literature_review` | 檢索、閱讀、摘要、比較或整理文獻與參考資料 |
| `idea_development` | 選題、構思、研究問題、研究設計、大綱或方案討論 |
| `data_analysis` | 數據清理、統計分析、結果解讀、製作圖表 |
| `code_assistance` | 編寫、修改、除錯或解釋程式碼 |
| `text_drafting` | 由 AI 產生新的成段文字（初稿、段落、摘要、回覆等），或大幅改寫內容 |
| `text_polishing` | 在用戶已寫好的文字上修改語法、措辭、格式，不新增實質內容 |
| `translation` | 把已有內容翻譯成另一種語言 |
| `other` | 與學術工作相關，但不屬於以上類別 |
| `unclassified` | 資訊不足，無法判斷類別 |

## 4. 對照條款，不得編造

`mapping_status` 只能是以下三個值之一：

- `matched`：`rules` 輸出中有**具體場景條款**直接適用。`matched_rule_ids` 至少列一個 rule_id，`reason` 說明為何適用；條款使用等級為「謹慎使用」「限制使用」「禁止使用」時，在 `reason` 中寫出。
- `unmatched`：沒有適用的具體條款。`matched_rule_ids` 必須是空陣列 `[]`，`reason` 說明未匹配的原因。
- `needs_context`：判斷所需的背景不足。`questions` 寫出具體問題；`matched_rule_ids` 可以列出可能適用的候選條款，也可以為空。

規則：

- `matched_rule_ids` 只能填寫本次 `rules` 輸出中出現的 rule_id，逐字複製。不要憑記憶或推測寫 ID，不要編造條款內容或原文位置。工具輸出中沒有的 ID 會被拒絕。
- 只適用於其他項目類型的條款不能引用（例如 `course.*` 只適用於 `coursework`）。
- `principle.*` 是通用原則，只能和具體場景條款一起引用；一項活動只對得上通用原則時，應標 `unmatched` 或 `needs_context`。
- 不要為了填滿欄位硬套條款。對不上就標 `unmatched`，讓用戶補充或更正。
- 項目或課程的額外要求比指南更嚴格或與之衝突時，在 `reason` 和 `review_items` 中指出。

## 5. 輸出 JSON 格式

只提交一個 JSON 物件，頂層只有 `activities` 陣列（至少一項）。每項活動的欄位：

| 欄位 | 類型 | 說明 |
| --- | --- | --- |
| `work_summary` | 字串，必填非空 | 一句話說明 AI 做了甚麼，並寫出作用對象 |
| `work_type` | 字串 | 第 3 節表中的值之一 |
| `mapping_status` | 字串 | `matched`、`unmatched`、`needs_context` 之一 |
| `matched_rule_ids` | 字串陣列 | `matched` 時至少一個；`unmatched` 時必須為 `[]` |
| `reason` | 字串 | 歸類與匹配理由；`matched` 時必填 |
| `suggested_scope` | 字串 | 作用範圍（章節、段落、檔案、函式等），未知時填 `""` |
| `review_items` | 物件陣列 | 1 至 4 項 `{"text": "..."}`，寫用戶採用前應親自檢查的具體事項 |
| `questions` | 字串陣列 | `needs_context` 時寫給用戶的問題；其他情況填 `[]` |

不要加入其他欄位，不要自行產生 ID、時間或核查狀態，這些由本地程式補上。文字欄位使用與用戶請求相同的語言。核查項是待辦事項，不要寫成「已完成」。

以下是「潤色論文第 2 節，並整理三篇文獻的對比」在 `paper` 項目中的完整示例。示例中的 rule_id 只說明寫法，實際提交前必須與本次 `rules` 輸出核對：

```json
{
  "activities": [
    {
      "work_summary": "潤色用戶已完成的論文第 2 節，修改語法與措辭",
      "work_type": "text_polishing",
      "mapping_status": "matched",
      "matched_rule_ids": ["writing.polishing"],
      "reason": "第 2 節由用戶撰寫，AI 只修改語法和表達，未新增實質內容，對應指南「潤色加工」。",
      "suggested_scope": "論文第 2 節",
      "review_items": [
        {"text": "逐項審閱修改，確認沒有改變原意。"},
        {"text": "確認修改後的專業術語與論文其他部分一致。"}
      ],
      "questions": []
    },
    {
      "work_summary": "整理並對比用戶提供的三篇文獻的方法與結論",
      "work_type": "literature_review",
      "mapping_status": "matched",
      "matched_rule_ids": ["research.lit_comparison"],
      "reason": "AI 對三篇文獻做了對比整理，對應指南「文獻對比」，使用等級為謹慎使用。",
      "suggested_scope": "三篇指定文獻的對比整理",
      "review_items": [
        {"text": "對照原文核對每篇文獻的方法、數據與結論是否轉述正確。"},
        {"text": "確認對比結論由自己判斷後才寫入論文。"}
      ],
      "questions": []
    }
  ]
}
```

需要背景時的單項寫法：

```json
{
  "work_summary": "為課程報告撰寫研究方法段落的初稿",
  "work_type": "text_drafting",
  "mapping_status": "needs_context",
  "matched_rule_ids": [],
  "reason": "不清楚這份報告是否屬於課程考核，以及課程是否允許 AI 撰寫報告內容。",
  "suggested_scope": "課程報告研究方法段落",
  "review_items": [{"text": "確認課程對 AI 撰寫報告內容的要求。"}],
  "questions": ["這份報告是否計入課程成績？課程是否限制使用 AI 撰寫報告內容？"]
}
```

## 6. 提交

1. 把 JSON 寫入一個暫存檔（例如 `/tmp/scholar_trace_analysis.json`），內容只有 JSON，不要加 Markdown 程式碼框。
2. 執行：

   ```bash
   python -m apps.extraction.adapter submit --project <項目 ID> --file <JSON 檔案> \
       --agent-name "<你的 Agent 名稱>" --model-name "<你的模型名稱>" \
       --request-text "<用戶本輪請求原文>"
   ```

   也可以用 `--file -` 從標準輸入讀取。
3. 按退出碼處理：
   - `0`：成功。標準輸出第一部分是分析摘要，最後一行是確認頁連結。
   - `2`：提交內容未通過校驗。標準錯誤列出欄位位置與原因（例如 `activities.0.matched_rule_ids.0: 條款 ID 不存在於規則庫`；`project_id` 開頭的錯誤表示項目 ID 寫錯）。按錯誤修正後重新提交，最多重試 3 次；修正條款時重新查看 `rules` 輸出，不要猜測。服務先檢查欄位格式，再檢查條款 ID，修正後可能出現新的錯誤，屬正常情況。
   - `1`：看標準錯誤。「項目不存在」時重新執行 `projects` 取得正確 ID；「無法連接 ScholarTrace 服務」時不要反覆重試，在回覆末尾告訴用戶服務未啟動，附上分析 JSON，請用戶啟動服務後再提交或手動補記。

## 7. 回覆末尾的展示

先照常交付用戶要的成果，再在回覆最後加一段，例如：

```text
---
**ScholarTrace 記錄**
<submit 輸出的分析摘要，原樣貼上>

請開啟確認頁，勾選實際採用的工作並修改採用範圍：<確認頁連結>
這些候選記錄尚未入庫，需您確認後才會保存。確認採用只表示這項 AI 工作用於您的成果，不代表已完成核查；請在記錄頁逐項完成核查後再勾選。
```

- 摘要中有「待確認」問題時，把問題再列給用戶。
- 匹配到「謹慎使用」「限制使用」「禁止使用」的條款時，明確提醒用戶。
- 不要替用戶確認採用，不要聲稱核查已完成，也不要自行呼叫確認或勾選核查項的接口。
