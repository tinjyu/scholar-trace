# ScholarTrace 三個模塊架構與開發計畫

ScholarTrace 在用戶現有的 AI Agent 上增加學術用途分析、使用記錄和人工核查功能。第一版採用單機本地服務，分為提取、存儲、展示與操作三個模塊，先打通一個項目從 AI 工作分析到最後使用說明的完整流程。

核心資料單位是 `record`：一次請求可能包含多項工作，每項工作形成一筆候選記錄。用戶確認實際採用了哪些工作、採用範圍多大後，系統才建立正式使用記錄。是否已完成人工核查，另外透過勾選狀態保存。

## 實作進度（2026-11-17）

2026-12-02 補充：新增聊天匯出檔匯入流程，支援 TXT／Markdown／HTML／JSON／JSONL／ZIP 的預覽、多輪分段、持久化背景分析、失敗重試、集中採用與忽略，以及正式記錄的原始消息追溯。新增 `ChatImport`、`ImportedConversation`、`ImportChunk` 資料表；匯入候選保存於 PostgreSQL，既有單次請求草稿仍使用原有記憶體存放方式。原聊天模型與分析模型分開記錄。

已完成可演示的 MVP，打通「分析 → 用戶確認 → 正式入庫 → 頁面勾選核查 → 導出說明」，包括複合任務、部分採用、編輯與手動補記。安裝、啟動與演示方式見 [README.md](README.md)。

| 部分 | 狀態 |
| --- | --- |
| 共用資料模型 | `apps/contracts.py`：`AnalysisResult`、`Activity`、`DraftBatch`、`Confirmation`、`ManualRecordInput`、`RecordPatch`、核查項輸入等 Pydantic 模型 |
| 存儲模塊 | 四個 models 與 migrations；`repository.py`、`service.py` 實作單一交易確認入庫、重試去重與衝突、手動補記、`expected_version` 鎖定修改、核查失效規則、核查項增刪改與勾選、進度計算、查詢與 Markdown／JSON 導出 |
| 提取模塊 | `rules/` 收錄清華大學人工智能學院 AI 使用指南條款；`rules.py`、`prompt.py`、`validator.py`、`service.py`（草稿暫存於服務記憶體）、`llm.py`（OpenAI 相容客戶端，配置只從 `SCHOLAR_TRACE_LLM_*` 環境變數或 `.env` 讀取，無預設模型）、`adapter.py`（宿主 Agent 本地工具） |
| 展示模塊 | 「本地接口草案」的 JSON 接口，另加 `POST /drafts/analyze` 及 Agent 用的項目與分析指令接口；Django Templates 頁面（本地 CSS／JS，可切換簡體／繁體），含記錄狀態、下一步提示和導出預覽 |
| Agent 接入 | `skills/scholar-trace/SKILL.md` 與 adapter CLI |
| 測試與評測 | 存儲約束、契約、確認／修改／核查流程（含並發版本衝突）、提取、接口與頁面、主機設定的自動化測試；`tests/cases/` 10 個端到端測例，由 `scripts/run_cases.py`、`eval.sh` 或網頁「分析質量評測」執行，最新報告 10 個測例 × 3 次 30/30 通過 |
| 運行方式 | Windows `set_up.bat`；Linux／macOS 使用既有 PostgreSQL；`docker compose up` 一鍵啟動 PostgreSQL 16 與網頁；`.devcontainer/` 支援 GitHub Codespaces。容器場景以 `SCHOLAR_TRACE_ALLOW_CONTAINER_HOSTS=1` 明確放行 compose 資料庫主機與 Codespaces 轉發網域，預設行為不變 |

尚未完成：人工標注約 40 條請求的提取品質評估、真人試用、宿主 hook 自動接入；草稿不持久化，服務重啟後未確認的候選需重新提交；沒有登入與多用戶支援。

## 整體架構

```mermaid
flowchart LR
    A[用戶現有 AI Agent 與 skill] --> E[提取模塊]
    R[本地指南規則與項目要求] --> E
    E --> D[結構化候選 record]
    D --> U[展示與操作模塊]
    U -->|確認採用或修改記錄| S[存儲模塊]
    U -->|更新核查勾選| S
    S --> DB[(本地 PostgreSQL)]
    S -->|查詢結果| U
    U --> O[使用說明與待核查清單]
```

| 部分 | 第一版方案 | 主要用途 |
| --- | --- | --- |
| Agent 接入 | skill 加一個可由 Agent 呼叫的本地工具適配器 | 注入分析規則，提交結構化分析結果 |
| 本地後端 | Python 與 Django | 接收候選記錄，提供確認、查詢及更新接口 |
| 資料契約 | Pydantic 模型 | 定義 record 格式，校驗欄位與資料類型 |
| 資料保存 | PostgreSQL，透過 Django ORM 存取 | 保存項目、正式記錄與核查狀態，使用資料庫約束 |
| 操作介面 | Django Templates 與本地 CSS、JavaScript | 顯示分析結果，編輯記錄，勾選核查項 |

三個模塊放在同一個 Django 項目中，按 Django app 分開組織，透過共用資料模型和服務函式協作。瀏覽器和 Agent 適配器都連接本機服務。Django views 處理請求，JSON 接口使用 `JsonResponse`；Pydantic 負責提取結果的結構校驗，Django models 定義持久保存的資料。

Django 與 PostgreSQL 都在用戶本機運行，只監聽本機地址。頁面資源隨應用提供，新增程式的外部通信限於用戶指定的 AI API。

### 資料庫選擇

本項目採用 PostgreSQL，透過 Django 官方支援的資料庫後端接入。它提供並發控制與 WAL 崩潰恢復機制，也便於日後把後端部署為服務。資料庫需要額外安裝、啟動與維護，開發時先使用本機 PostgreSQL。

SQLite 支援 ACID 交易，適合單機、較低寫入並發的應用。改用 PostgreSQL 主要是選擇伺服器型資料庫的並發能力和管理方式；記錄完整性仍由提取、用戶確認及資料庫提交共同保障。

## 提取模塊

### 職責與處理流程

提取模塊把用戶的工作拆解為可檢查的候選 record，並解釋每項工作與指南條款的對應關係。

1. 讀取本地指南規則、項目類型、課程要求及本次請求所需的工作背景。
2. 透過 skill 要求用戶現有的 AI Agent 辨識工作。複合請求需要列出多項活動，例如文獻整理與初稿潤色分開輸出。
3. Agent 回傳 JSON，包含工作類別、匹配條款、歸類理由、作用範圍及待核查事項。
4. 本地程式校驗資料結構、必填欄位及條款 ID，再補上項目、記錄 ID 和規則版本。
5. 在 Agent 回覆末尾顯示分析與提醒，並把候選記錄交給操作介面，等待用戶確認實際採用情況。

若條款匹配所需的背景不足，先詢問用戶。規則未涵蓋的工作可以明確標記為未匹配，讓用戶補充或更正，避免為了填滿欄位而編造條款。

### 內部組件

| 組件 | 輸入 | 輸出 |
| --- | --- | --- |
| `rules.py` | 指南規則檔、項目要求 | 可引用的條款與版本 |
| `prompt.py` | 條款、工作背景、輸出格式 | 給 Agent 的分析指令 |
| `validator.py` | Agent 產生的 JSON | 校驗後的候選記錄，或具體欄位錯誤 |
| `service.py` | 候選活動、項目資訊 | 補齊本地 ID 的 `DraftBatch` |
| `adapter.py` | Agent 本地工具呼叫 | 提交草稿至本機服務，回傳確認入口 |

指南規則人工整理為本地 JSON，保留本地 `rule_id`、原文位置、適用條件與版本。`rule_id` 是系統內部索引，正式顯示時同時提供指南中的實際位置。

第一版先接一種能呼叫本地工具的 Agent。Agent 在既有模型呼叫中完成分析，本地適配器提交分析結果；若宿主提供 hook，之後可接到同一個提交接口。自動記錄的範圍是經此適配器接入的活動，其他活動可由用戶手動補記。

### 結構化輸出示例

以下為 Agent 回傳格式，條款 ID 為示意值，實作時使用本地規則庫中的有效 ID。

```json
{
  "activities": [
    {
      "work_summary": "潤色已完成的論文第 2 節",
      "work_type": "text_polishing",
      "mapping_status": "matched",
      "matched_rule_ids": ["example.polishing"],
      "reason": "請求已有初稿，工作內容是修改語法和表達。",
      "suggested_scope": "論文第 2 節",
      "review_items": [
        {"text": "逐項審閱修改，確認沒有改變原意。"},
        {"text": "確認修改後的專業術語與論文其他部分一致。"}
      ]
    }
  ]
}
```

Agent 提供分析內容；程式產生 ID、設定初始核查狀態。欄位校驗負責檢查格式和引用是否有效，工作分類是否正確則透過人工標注評估及用戶更正確認。

## 存儲模塊

### 職責與資料邊界

存儲模塊管理正式使用記錄。它接收用戶的採用確認與修改操作，處理資料庫讀寫，並提供展示模塊所需的查詢結果。

候選記錄先保留在本次本地服務工作階段的記憶體中，第一版使用單一 Django 程序保存這部分狀態。未確認或未採用的候選項不寫入正式使用記錄；關閉服務後，未確認內容可重新提交或手動補記。用戶確認後，程式把採用範圍、匹配條款和核查項一起提交至 PostgreSQL，成功後回報已保存。

### 共用資料模型

| 模型 | 產生時點 | 關鍵欄位 |
| --- | --- | --- |
| `AnalysisResult` | Agent 完成分析 | 活動列表、類別、條款 ID、理由、建議範圍、核查項文字 |
| `DraftBatch` | 本地校驗完成 | `operation_id`、`project_id`、候選活動 ID、規則版本、分析內容 |
| `Confirmation` | 用戶確認實際採用 | 選中的候選活動 ID、更正後內容、每項活動的實際採用範圍 |
| `UsageRecord` | 確認後入庫 | 正式記錄 ID、項目、工作內容、條款、採用範圍、核查項及時間 |
| `ReviewItem` | 建立正式記錄時 | 核查項 ID、所屬記錄、文字、`checked`、`checked_at` |

一個複合請求可以產生多筆正式記錄，也可以只採用其中一筆。`operation_id` 關聯同一次操作中的活動；候選活動 ID 在確認後沿用為正式記錄 ID，讓重複確認能識別同一筆活動。

### 資料庫表設計

第一版建立四張業務表，使用 Django models 的 `Meta.db_table` 明確指定下列實際表名。Django 自帶的 migration、帳號或管理後台資料表另由框架管理。第一版以本機單用戶為範圍，業務表暫不加入用戶帳號外鍵。

| Django model | PostgreSQL 表名 | 一筆資料代表甚麼 |
| --- | --- | --- |
| `Project` | `projects` | 一個大作業、論文或研究項目 |
| `UsageRecord` | `records` | 用戶已確認實際採用的一項 AI 工作 |
| `RecordRule` | `record_rules` | 一筆使用記錄所引用的一個條款及其當時內容 |
| `ReviewItem` | `review_items` | 一項可由用戶勾選的人工核查事項 |

```mermaid
erDiagram
    projects ||--o{ records : contains
    records ||--o{ record_rules : cites
    records ||--o{ review_items : checks
```

#### 共用欄位約定

- 所有主鍵使用 `uuid`。由本地程式產生 UUID，不由 AI 決定；正式記錄沿用候選活動 ID，讓重試能辨識同一項工作。
- 時間使用 PostgreSQL `timestamptz`，Django 啟用 `USE_TZ=True`，程式寫入 UTC 時間，介面按本機時區顯示。
- 下表「預設」指 Django 或服務建立資料時填入的值，並不表示資料庫一定存在相同的 SQL `DEFAULT`。主鍵、外鍵、非空、唯一及檢查約束則透過 migrations 建立在資料庫中。
- 可省略的文字欄位統一保存空字串 `''`，不用 `NULL`。只有確實沒有對應時刻的時間欄位使用 `NULL`。
- 「不可空白」表示先去除頭尾空白，結果必須有內容；對指定欄位另加資料庫 `CHECK (btrim(欄位) <> '')`。
- `created_at` 建立後不修改；`updated_at` 在相關資料更新時由服務明確更新，使用 ORM 批量更新時也要帶上時間。

| PostgreSQL 型別 | Django 欄位 |
| --- | --- |
| `uuid` 主鍵 | `UUIDField(primary_key=True)` |
| `uuid` 外鍵 | `ForeignKey`，資料庫欄位為 `project_id` 或 `record_id` |
| `varchar(n)` | `CharField(max_length=n)` |
| `text` | `TextField` |
| `boolean` | `BooleanField` |
| `integer` | `IntegerField`，搭配下列數值約束 |
| `timestamptz` | `DateTimeField` |

#### projects 項目表

| 欄位 | PostgreSQL 型別 | 可為 NULL | 建立時預設 | 說明與約束 |
| --- | --- | --- | --- | --- |
| `id` | `uuid` | 否 | 程式產生 UUID | 主鍵 |
| `name` | `varchar(200)` | 否 | 無，必填 | 項目名稱，不可空白；允許不同項目同名 |
| `project_type` | `varchar(24)` | 否 | `other` | 項目類型，取值見下方列舉表 |
| `description` | `text` | 否 | `''` | 項目背景、研究內容等補充說明 |
| `requirements` | `text` | 否 | `''` | 具體課程要求、核心工作範圍及額外 AI 使用限制 |
| `created_at` | `timestamptz` | 否 | 程式目前時間 | 項目建立時間 |
| `updated_at` | `timestamptz` | 否 | 程式目前時間 | 項目設定最後修改時間 |

項目仍有正式記錄時，Django 使用 `PROTECT` 禁止刪除項目。用戶需先處理其使用記錄，才可刪除項目。修改項目要求不自動重寫已保存記錄的條款快照。

#### records 正式使用記錄表

一列代表一項已確認採用的工作。例如同一請求包含文獻整理和文字潤色，若兩項都採用，建立兩列；若只採用潤色，則只建立一列。

| 欄位 | PostgreSQL 型別 | 可為 NULL | 建立時預設 | 說明與約束 |
| --- | --- | --- | --- | --- |
| `id` | `uuid` | 否 | 候選活動 ID；手動補記時預先產生 | 主鍵；同一次提交重試沿用此 ID |
| `project_id` | `uuid` | 否 | 無，必填 | 外鍵指向 `projects.id`，Django 刪除策略為 `PROTECT` |
| `operation_id` | `uuid` | 否 | 本次操作 ID | 關聯同一請求的多項工作；手動補記也產生一個操作 ID |
| `source` | `varchar(16)` | 否 | `agent` | 記錄最初來自 Agent 或手動補記，後續人工修改不改變來源 |
| `work_summary` | `text` | 否 | 無，必填 | AI 做了甚麼工作，不可空白 |
| `work_type` | `varchar(40)` | 否 | `unclassified` | 工作分類，取值見列舉表 |
| `mapping_status` | `varchar(24)` | 否 | `needs_context` | 已匹配、未匹配或仍需背景資訊 |
| `reason` | `text` | 否 | `''` | 歸類理由或無法匹配的原因；`matched` 時不可空白 |
| `adopted_scope` | `text` | 否 | 無，由用戶確認 | 實際採用範圍，例如「論文第 2 節前兩段」，不可空白 |
| `adoption_extent` | `varchar(16)` | 否 | `full` | 該項候選工作的全部採用或部分採用 |
| `agent_name` | `varchar(120)` | 否 | `''` | 宿主或工具名稱，由接入程式提供，未知時留空 |
| `model_name` | `varchar(200)` | 否 | `''` | 使用的模型名稱，無法取得或手動補記不清楚時留空 |
| `occurred_at` | `timestamptz` | 否 | 本次提取時刻 | AI 參與該工作的時間，手動補記時可由用戶指定歷史時間 |
| `confirmed_at` | `timestamptz` | 否 | 無，由確認服務填入 | 用戶確認實際採用的時刻；不接受 Agent 填寫 |
| `note` | `text` | 否 | `''` | 用戶的更正理由、補充說明 |
| `version` | `integer` | 否 | `1` | 記錄內容版本，必須至少為 1，供更新時檢查是否已被修改 |
| `created_at` | `timestamptz` | 否 | 程式目前時間 | 正式記錄入庫時間 |
| `updated_at` | `timestamptz` | 否 | 程式目前時間 | 記錄、條款或核查項最後變動時間 |

`operation_id` 是操作分組欄位，不是唯一欄位，也不是外鍵；第一版不另建請求表或保存完整對話。`occurred_at`、`confirmed_at`、`created_at` 分別表示 AI 工作發生、用戶確認及正式保存的時間。

正式表中不設「未採用」或「待確認」資料列。未知類別或未匹配條款的已採用工作仍可保存，介面顯示其待補充狀態，方便用戶後續修正。

建立後，`id`、`project_id`、`operation_id`、`source`、`confirmed_at`、`created_at` 保持不變。用戶可更正工作內容、分類、採用範圍、發生時間及說明；`version`、`updated_at` 由服務維護。

#### record_rules 條款引用快照表

一筆正式記錄可以對應零個、一個或多個條款。資料從該次匹配使用的本地規則版本複製，讓歷史記錄能顯示當時的依據。

| 欄位 | PostgreSQL 型別 | 可為 NULL | 建立時預設 | 說明與約束 |
| --- | --- | --- | --- | --- |
| `id` | `uuid` | 否 | 程式產生 UUID | 主鍵 |
| `record_id` | `uuid` | 否 | 無，必填 | 外鍵指向 `records.id`，Django 刪除策略為 `CASCADE` |
| `rule_id` | `varchar(128)` | 否 | 無，必填 | 本地規則庫中的穩定條款 ID，不可空白 |
| `rule_version` | `varchar(64)` | 否 | 無，必填 | 當時使用的本地規則版本，不可空白 |
| `rule_title` | `varchar(255)` | 否 | 無，從規則複製 | 條款標題，不可空白 |
| `usage_level` | `varchar(80)` | 否 | `''` | 從規則複製的使用建議等級；該條款沒有獨立等級時留空 |
| `text_snapshot` | `text` | 否 | 無，從規則複製 | 當時引用的條款內容，不可空白 |
| `source_ref` | `text` | 否 | 無，從規則複製 | 原文的章節、頁碼或其他定位資訊，不可空白 |
| `source_url` | `text` | 否 | `''` | 原始指南網址；本地或用戶自訂規則可以留空 |
| `created_at` | `timestamptz` | 否 | 程式目前時間 | 此次條款關聯建立時間 |

同一筆記錄中，`(record_id, rule_id)` 必須唯一，每個條款只保留一個當前引用版本。`rule_id` 參照本地 JSON 規則庫，因此不設資料庫外鍵。新建或更換引用時校驗 ID 和版本；讀取歷史記錄時直接使用快照。更新規則檔不覆蓋歷史快照，用戶主動重新匹配時才更換該筆記錄的引用。

#### review_items 人工核查項表

每個核查事項單獨一列，以支持逐項勾選、重新開啟頁面後恢復狀態，以及按未檢查事項篩選。

| 欄位 | PostgreSQL 型別 | 可為 NULL | 建立時預設 | 說明與約束 |
| --- | --- | --- | --- | --- |
| `id` | `uuid` | 否 | 程式產生 UUID | 主鍵 |
| `record_id` | `uuid` | 否 | 無，必填 | 外鍵指向 `records.id`，Django 刪除策略為 `CASCADE` |
| `text` | `text` | 否 | 無，必填 | 用戶應檢查的具體事項，不可空白 |
| `position` | `integer` | 否 | 程式依次分配 | 在該筆記錄內的顯示順序，從 0 開始，必須大於或等於 0 |
| `checked` | `boolean` | 否 | `false` | 用戶是否已完成這一項檢查 |
| `checked_at` | `timestamptz` | 是 | `NULL` | 勾選時由後端填寫；取消勾選或核查失效時清空 |
| `note` | `text` | 否 | `''` | 用戶對這項核查的補充說明 |
| `created_at` | `timestamptz` | 否 | 程式目前時間 | 核查項建立時間 |
| `updated_at` | `timestamptz` | 否 | 程式目前時間 | 核查文字、備註或勾選狀態最後修改時間 |

`(record_id, position)` 必須唯一。建立核查項時，程式固定填入 `checked=false`、`checked_at=NULL`；Agent 只能提供核查文字，不能把某項工作標成已檢查。

新增核查項時，在鎖定父記錄的交易中分配下一個 `position`。刪除後允許順序號有間隔，第一版介面不提供重新排序。

#### 列舉值

使用 Django `TextChoices` 表達以下值，並在資料庫加入對應的 `CheckConstraint`，確保直接寫入也不能產生表外的值。

| 欄位 | 允許值與意義 |
| --- | --- |
| `projects.project_type` | `coursework` 大作業、`paper` 論文、`thesis` 學位論文、`other` 其他 |
| `records.source` | `agent` 經 Agent 接入、`manual` 用戶手動補記 |
| `records.work_type` | `literature_review` 文獻工作、`idea_development` 構思討論、`data_analysis` 數據整理分析、`code_assistance` 程式碼輔助、`text_drafting` 文字初稿、`text_polishing` 潤色、`translation` 翻譯、`other` 其他、`unclassified` 待分類 |
| `records.mapping_status` | `matched` 已匹配條款、`unmatched` 沒有匹配條款、`needs_context` 還需背景資訊或人工判斷 |
| `records.adoption_extent` | `full` 全部採用該項候選工作、`partial` 只採用其中一部分 |

`work_type` 是本工具的工作分類，指南中的條款及使用建議另外保存在 `record_rules`。`partial` 必須同時填清楚 `adopted_scope`，例如具體段落、檔案或功能。

#### 資料庫約束與索引

| 類型 | 明確規則 |
| --- | --- |
| 主鍵 | 四張表的 `id` 均為 UUID 主鍵 |
| 外鍵 | `records.project_id`、`record_rules.record_id`、`review_items.record_id` 必須指向存在的父資料 |
| 唯一約束 | `record_rules(record_id, rule_id)`、`review_items(record_id, position)` |
| 必填文字檢查 | 上表標為不可空白的欄位，加入去除頭尾空白後非空的 `CHECK`；`reason` 只在 `mapping_status='matched'` 時要求非空 |
| 列舉檢查 | 項目類型、來源、工作類型、匹配狀態、採用程度都限定為上表中的值 |
| 數值檢查 | `records.version >= 1`、`review_items.position >= 0` |
| 勾選時間檢查 | `checked=true` 時 `checked_at IS NOT NULL`，`checked=false` 時 `checked_at IS NULL` |
| 記錄列表索引 | `records(project_id, occurred_at DESC, id)`，支持按項目及發生時間穩定排序 |
| 工作類型篩選索引 | `records(project_id, work_type, occurred_at DESC)` |
| 同次操作查詢索引 | `records(project_id, operation_id)` |
| 未核查項查詢索引 | `review_items(record_id, checked)`；核查項排序使用上述唯一約束產生的索引 |

以下跨表條件由 `service.py` 在同一筆交易內校驗：`matched` 的記錄至少有一筆 `record_rules`；`unmatched` 的記錄沒有條款關聯；候選項目與確認提交的 `project_id` 必須一致。這些條件不使用跨表 `CHECK`。

表中刪除策略指 Django 的 `on_delete` 行為。透過 ORM 刪除正式記錄時，在同一交易中刪除其條款關聯及核查項；原始 SQL 操作仍須符合資料庫的外鍵約束。

#### 確認入庫與重複提交

1. 提取結果先留在記憶體，帶有 `project_id`、`operation_id` 和每項工作的候選活動 ID。
2. 用戶選出真正採用的工作，確認或更正類別、條款和實際採用範圍。
3. 確認服務校驗欄位、項目及條款，填入伺服器產生的 `confirmed_at`；在一個最外層 `transaction.atomic()` 中建立所選的 `records`、`record_rules`、`review_items`。
4. 所選工作全部提交成功後，介面才顯示已保存；未選中的候選活動不建立正式記錄。
5. 重試時沿用同一個記錄 ID。若該 ID 已存在且項目、操作及確認內容一致，返回既有記錄；若內容不同，回覆衝突並要求走修改接口，避免以重試覆蓋既有記錄。

手動補記也需要用戶確認實際使用，並在一次提交開始時產生及保留記錄 ID、操作 ID，重試時沿用。`source` 設為 `manual`，`occurred_at` 可填原先使用 AI 的時間，`confirmed_at` 保留本次補記確認的時間。

#### 人工修改與核查狀態

- 記錄內容更新請求攜帶 `expected_version`。服務鎖定記錄並核對當前 `version`，符合才修改並加 1；版本不同時回覆衝突，介面重新載入後讓用戶操作。
- 修改工作摘要、類別、實際採用範圍、採用程度、匹配狀態、歸類理由或條款引用時，把該記錄所有核查項重設為未檢查，並清空 `checked_at`。
- 修改核查項文字時，只重設該核查項。新增、刪除或修改核查文字亦會更新父記錄的 `version`，讓舊頁面不能勾選過期的核查內容。
- 更正記錄備註、工具標識或發生時間時，保留核查結果，但仍增加 `version`。僅更新核查項備註時，不增加內容版本，更新該項及父記錄的 `updated_at`。
- 勾選接口亦攜帶所見的記錄版本，在同一交易中鎖定父記錄並核對版本，再更新該項的 `checked` 和 `checked_at`。勾選與取消勾選不增加內容 `version`，但更新核查項及父記錄的 `updated_at`。

整筆記錄的核查進度由子表計算，不另外保存 `is_checked` 或總完成數：

| 介面狀態 | 計算條件 |
| --- | --- |
| `not_configured` 尚未設定核查項 | 核查項總數為 0，不算已完成 |
| `pending` 未開始 | 總數大於 0，已勾選數為 0 |
| `in_progress` 檢查中 | 已勾選數大於 0 且小於總數 |
| `completed` 已完成目前清單 | 總數大於 0，所有核查項均已勾選 |

「查看待核查記錄」包含前三種狀態。條款未匹配與核查進度分開顯示；勾選完目前清單不會自動把 `mapping_status` 改為 `matched`。

進度統計按 `review_items.id` 計數；同時讀取多筆條款引用時，避免聯表造成核查項重複計數。

### 內部組件

- `models.py`：定義項目、正式記錄、條款關聯與核查項，設定外鍵和唯一性約束。
- `migrations/`：保存 Django 的資料表結構變更，透過 migrations 建表與更新。
- `repository.py`：透過 Django ORM 集中提供新增、查詢、更新和刪除操作。
- `service.py`：處理採用確認、部分採用、更正及核查狀態更新，控制交易範圍。

資料庫連線集中在 Django 的 `DATABASES` 設定中，帳號及連線密碼從本機環境設定讀取。

### 保存與備份安排

確認入庫時，用 `transaction.atomic()` 把正式記錄、條款關聯和核查項包在同一筆交易中，離開最外層交易並提交成功後才回覆已保存。記錄 ID 設為唯一，重複確認同一候選項時返回既有記錄；必要欄位與外鍵由資料庫約束。

資料表變更由 Django migrations 管理。資料庫備份使用 `pg_dump` 匯出至用戶指定的本地位置，排程與保留期限在部署時設定，並驗證備份可恢復。程式的 Markdown、JSON 導出保留為使用說明與核查清單，完整資料庫備份另外管理。

用戶可修改類別、條款、內容與採用範圍，服務依上述版本及核查失效規則處理，之後由用戶重新勾選需要再次檢查的事項。

## 展示與操作模塊

### 介面安排

| 介面 | 顯示內容 | 用戶操作 |
| --- | --- | --- |
| 項目與記錄列表 | 項目、使用記錄、工作類別、核查進度 | 切換項目、篩選未檢查記錄、搜尋、補記 |
| 本次分析確認面板 | 候選工作、匹配條款、AI 歸類理由、建議作用範圍 | 更正分析、選擇實際採用項目、填寫部分採用範圍、確認入庫 |
| 記錄詳情與核查面板 | 採用範圍、條款依據、逐項核查清單 | 修改或刪除記錄、勾選已檢查內容、查看待檢查事項 |

記錄列表提供使用說明和核查清單的導出入口。第一版使用固定模板，從正式記錄整理工作用途、作用範圍及核查狀態，導出 Markdown 或 JSON，交由用戶作最後審閱。

### 勾選狀態

每個核查項初始為 `checked=false`。用戶勾選後，介面呼叫後端更新資料庫，重新開啟頁面時讀回保存的狀態。介面可顯示「已檢查 2／3 項」，並篩選仍有未檢查事項的記錄。

確認採用只表示這項 AI 工作真正用於成果，核查勾選表示用戶已完成對應檢查。前者不會自動勾選後者。

### 本地接口草案

| 接口 | 用途 | 主要處理模塊 |
| --- | --- | --- |
| `POST /drafts` | 接收 Agent 分析，校驗並暫存候選記錄 | 提取 |
| `GET /drafts/{operation_id}` | 讀取本次候選工作，供介面確認 | 提取 |
| `POST /records/confirm` | 提交用戶選擇及更正內容，建立正式記錄 | 存儲 |
| `GET /projects/{id}/records` | 按項目、類別、核查狀態查詢 | 存儲 |
| `POST /records/manual` | 手動補記已實際採用的 AI 工作 | 存儲 |
| `PATCH /records/{id}` | 修改工作內容、類別及作用範圍 | 存儲 |
| `DELETE /records/{id}` | 刪除記錄 | 存儲 |
| `POST /records/{id}/review-items` | 手動增加核查事項 | 存儲 |
| `PATCH /records/{id}/review-items/{item_id}` | 更新核查文字、備註或用戶勾選 | 存儲 |
| `DELETE /records/{id}/review-items/{item_id}` | 刪除核查事項 | 存儲 |
| `GET /projects/{id}/export` | 導出使用說明和核查清單 | 展示組裝，存儲提供資料 |

展示模塊透過接口操作資料，資料庫讀寫集中在存儲模塊。採用確認時，後端再次校驗更正後的欄位與條款引用；修改及核查勾選請求攜帶所見的 `expected_version`。

核查文字編輯與勾選分開提交；更改文字的請求按前述規則重設狀態。核查項的查詢與更新同時限定 URL 中的 `record_id`，確保操作的是該筆記錄下的事項。

## 一個完整任務

1. 用戶請 Agent「整理所提供文獻的對比，並潤色已完成的論文第 2 節」。
2. 提取模塊形成兩筆候選活動，在回覆末尾顯示分類、條款及理由。
3. 用戶只採用第 2 節的部分潤色，在確認面板取消文獻整理，將採用範圍改為「第 2 節前兩段」。
4. 存儲模塊只建立一筆正式使用記錄，其核查項全部處於未檢查狀態。
5. 用戶審閱修改後，勾選已完成的核查項，狀態保存至資料庫。
6. 提交前，用戶篩選剩餘待檢查事項，完成核查，導出並審閱 AI 使用說明。

## 建議目錄

以下為開發時的目錄安排。

```text
scholar-trace/
├── PLAN.md
├── README.md
├── manage.py
├── config/                  # Django settings、urls、啟動設定
├── apps/
│   ├── contracts.py          # 三個模塊共用的資料模型
│   ├── extraction/          # 規則、分析指令、校驗、Agent 適配器
│   ├── storage/             # Django models、migrations、ORM、記錄與核查服務
│   └── presentation/        # Django views、urls、templates、static、導出模板
├── skills/
│   └── scholar-trace/
│       └── SKILL.md         # 給宿主 Agent 的使用規則與工具說明
├── rules/                   # 整理後的指南規則與來源位置
├── tests/
│   ├── extraction/          # 格式校驗、人工標注案例
│   ├── workflow/            # 確認、修改、核查勾選等流程測試
│   └── fixtures/            # 測試資料與固定模型輸出
└── data/                    # 本地導出與備份，開發時加入 Git 忽略設定
```

## 開發順序與預計工時

| 階段 | 工作與交付 | 預計工時 |
| --- | --- | --- |
| 方案設計 | 確定 record 格式、指南規則結構、接口與介面草圖 | 8 人時 |
| 提取模塊 | 整理規則、接入一種 Agent、輸出及校驗候選 record | 14 人時 |
| 存儲模塊 | 配置 PostgreSQL、建立 models 與 migrations、確認入庫、查詢修改及備份 | 12 人時 |
| 展示模塊 | 使用 Django Templates 實作記錄列表、採用確認、核查勾選及導出 | 14 人時 |
| 用戶測試 | 真人試用、收集反饋、修正與複測 | 12 人時 |
| 合計 |  | 60 人時 |

先共同確定 `contracts.py` 中的資料模型，再按實際情況分工。接口確定後，提取模塊可用固定 JSON 驗證輸出，存儲模塊可用假資料驗證接口，展示模塊可用模擬接口開發，之後再接到一起。存儲與完整流程測試使用 PostgreSQL 測試資料庫，測試資料與實際記錄分開。

第一個可演示版本先完成「一項工作提取、用戶確認、正式入庫、頁面勾選、導出說明」。再加入複合任務、部分採用與編輯補記，逐步完成三個模塊。

## 評估安排

| 方面 | 方法 | 觀察內容 |
| --- | --- | --- |
| 提取品質 | 準備約 40 條人工標注請求，涵蓋多任務及相似表述 | 工作項遺漏、錯分類、條款匹配與解釋是否一致 |
| 確認流程 | 使用固定分析結果編寫自動化流程測試 | 未確認不形成正式記錄，部分採用範圍正確，修改與核查勾選可完整跑通 |
| 使用效果 | 邀請學生與教師實際操作，先做統一模擬任務，再用於一段實際工作 | 遺漏數量、最後整理用時、勾選與修改是否方便，以及提醒負擔 |

提取品質可沿用開題中的初步目標：工作類別召回率至少 95%，條款匹配準確率至少 90%，同時記錄錯分類數量。流程測試使用模擬模型輸出，真人試用則評估完整操作體驗。試用者初步按 5 名學生、1 名教師安排，成員分工與具體試用對象按實際情況確定。

## 參考資料

- [清華大學人工智能學院 AI 使用指南](https://collegeai.tsinghua.edu.cn/pdf/GuidelinesforAIUse.pdf)：本地規則整理的來源。
- [Django 資料庫支援](https://docs.djangoproject.com/en/stable/ref/databases/)：PostgreSQL 接入與資料庫差異。
- [Django 請求與回應](https://docs.djangoproject.com/en/stable/ref/request-response/)：本地接口與 JSON 回應。
- [Django 資料庫交易](https://docs.djangoproject.com/en/stable/topics/db/transactions/)：交易範圍與提交處理。
- [Django Model 欄位](https://docs.djangoproject.com/en/stable/ref/models/fields/)：UUID、欄位型別與外鍵映射。
- [Django 資料約束](https://docs.djangoproject.com/en/stable/ref/models/constraints/)：資料庫檢查及唯一性約束。
- [Django 時區支援](https://docs.djangoproject.com/en/stable/topics/i18n/timezones/)：時間保存與顯示約定。
- [Pydantic Models](https://docs.pydantic.dev/latest/concepts/models/)：共用資料模型、欄位約束與結構化輸出。
- [PostgreSQL 資料約束](https://www.postgresql.org/docs/current/ddl-constraints.html)：外鍵、唯一性及 CHECK 的適用範圍。
- [PostgreSQL 並發控制](https://www.postgresql.org/docs/current/mvcc-intro.html)：並發存取與一致性。
- [PostgreSQL WAL](https://www.postgresql.org/docs/current/wal-intro.html)：持久化與崩潰恢復。
- [PostgreSQL SQL Dump](https://www.postgresql.org/docs/current/backup-dump.html)：資料庫備份與恢復。
- [SQLite 交易機制](https://www.sqlite.org/transactional.html)：SQLite 的 ACID 交易能力。
