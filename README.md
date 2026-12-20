# ScholarTrace

[![在 GitHub Codespaces 開啟](https://github.com/codespaces/badge.svg)](https://codespaces.new/tinjyu/scholar-trace/tree/mvp)

ScholarTrace 為你既有的 AI Agent 加上學術用途的使用記錄：把每次 AI 做的工作按 AI 使用指南歸類，由你確認實際採用了哪些，再逐項人工核查，最後導出可附在作業或論文後的 AI 使用說明。完整設計見 [PLAN.md](PLAN.md)。

## 能做什麼

流程是「分析 → 確認 → 核查 → 導出」。例如你對 AI 說：「整理所提供文獻的對比，並潤色已完成的論文第 2 節」：

1. **分析**：拆成兩項工作——「文獻整理」和「文字潤色」，各自對應[清華大學人工智能學院 AI 使用指南](https://collegeai.tsinghua.edu.cn/pdf/GuidelinesforAIUse.pdf)的條款，附上歸類理由和待核查事項。
2. **確認**：你只採用了潤色的一部分，就把文獻整理取消，潤色選「部分採用」並填實際範圍「第 2 節前兩段」，保存為正式記錄。
3. **核查**：逐項勾選「確認沒有改變原意」等核查項；修改記錄內容後，核查會自動重設。
4. **導出**：產生 Markdown／JSON 格式的 AI 使用說明。

分析可以由網頁呼叫模型完成，也可以由你自己的 Agent（Codex、Claude Code 等）按 skill 提交。

## 快速開始

三種方式任選，由易到難。啟動後在瀏覽器開啟 <http://127.0.0.1:8000/>（Codespaces 會自動開啟）。

### A. GitHub Codespaces（不用本機安裝）

1. 點上方「Open in GitHub Codespaces」按鈕，再按「Create codespace」。
2. 等待建立完成（首次約數分鐘）：會自動啟動 PostgreSQL 16、安裝依賴、建立資料表，並在終端執行服務、在瀏覽器開啟 8000 埠的頁面。
3. 需要模型分析時，先按下文[「模型配置」](#模型配置)設定 Codespaces secrets。

服務在 VS Code 終端前台執行；關掉後可在終端重新執行 `python manage.py runserver 0.0.0.0:8000`。資料保存在這個 codespace 內，刪除 codespace 即一併刪除。

### B. Docker

需要 Docker 與 Docker Compose v2。

```bash
cp .env.example .env     # 選填：取消註解並填寫 SCHOLAR_TRACE_LLM_*
docker compose up --build
```

Compose 會啟動 PostgreSQL 16 和網頁服務，啟動時自動執行 migrate。資料庫設定已固定在 `docker-compose.yml`，`.env` 只讀取模型配置。

<details>
<summary>Docker 常用操作</summary>

```bash
SCHOLAR_TRACE_PORT=8001 docker compose up --build   # 改用其他本機埠
docker compose up -d                                # 修改 .env 後重建 web 容器
docker compose down                                 # 停止，保留資料
docker compose down -v                              # 停止並刪除資料庫資料
docker compose exec web python scripts/run_cases.py --mock    # 離線評測
docker compose exec -T db pg_dump -U scholar_trace -Fc scholar_trace > scholar_trace.dump   # 備份
```

- 服務只綁定 `127.0.0.1`，資料庫不對外開放埠；資料保存在 Docker volume `pgdata`。
- 容器內產生的評測報告不會寫回倉庫，需要時用 `docker compose cp web:/app/reports ./reports-docker` 取出。
- 容器內連本機上的模型服務（Ollama、vLLM）時，位址用 `http://host.docker.internal:<埠>/v1`，且模型服務須監聽 `0.0.0.0` 而非只聽 `127.0.0.1`。

</details>

### C. 本機手動安裝

需要 Python 3.11 以上和 PostgreSQL。

**Windows**：在專案根目錄執行 `.\set_up.bat`，自動建立 `.venv`、下載並初始化專案專用的 PostgreSQL 17、產生 `.env` 並建立資料表（詳見下方折疊說明）。之後：

```powershell
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

**Linux／macOS**：自行準備 PostgreSQL（只能監聽本機地址），建立資料庫和具 `CREATEDB` 權限的帳號，然後：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env          # 填寫 DJANGO_SECRET_KEY、POSTGRES_* 實際值
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver 127.0.0.1:8000
```

沒有現成 PostgreSQL 時可以用 Docker 起一個，`.env` 中的 `POSTGRES_PORT` 填相同的埠：

```bash
docker run -d --name scholar-trace-pg -p 127.0.0.1:5432:5432 \
  -e POSTGRES_USER=scholar_trace -e POSTGRES_PASSWORD=<密碼> -e POSTGRES_DB=scholar_trace postgres:16
```

`DJANGO_DEBUG=true` 時由 runserver 提供頁面所需的 CSS／JS，頁面不使用 CDN。

<details>
<summary>Windows 初始化細節</summary>

需要 **64 位 Windows、64 位 Python 3.11–3.14**，首次安裝時需要網絡。不需預先安裝 PostgreSQL，也不需手動啟用虛擬環境。

`set_up.bat` 會呼叫 `scripts/setup-local-db.ps1`，自動尋找可用的 Python，建立獨立 `.venv`、安裝 requirements、下載 [EDB 官方 PostgreSQL 二進位包](https://www.enterprisedb.com/download-postgresql-binaries)、初始化 PostgreSQL 17.12、產生本機 `.env`、建立資料庫和專用帳號，再執行 migrations 與 Django 檢查。只提取伺服器、客戶端工具與依賴；不安裝 Windows 系統服務。首次下載約 370 MiB。

同一指令可重複執行：保留 `.env` 密碼和已存在的資料，重用虛擬環境及 PostgreSQL 安裝，套用尚未執行的 migrations。組員 pull 更新後也可重跑。失敗時傳回非零退出碼並指出失敗步驟，修正後重跑即可。

```powershell
.\set_up.bat -RunTests      # 同時執行資料庫測試
.\set_up.bat -Port 55433    # 首次安裝時預設 55432 埠被佔用
```

`-Port` 只在新建環境時寫入 `.env`；已有環境若指定不同埠，腳本會停止並保留原設定。成功後顯示 `Setup complete`。

| 設定 | 值 |
| --- | --- |
| Host／Port | `127.0.0.1`／`55432` |
| Database／User | `scholar_trace`／`scholar_trace` |
| Password | 在本機 `.env`，自動隨機產生 |
| PostgreSQL binaries | `.local/pgsql/` |
| 資料庫實際資料 | `.local/pgdata/` |
| 資料庫日誌 | `.local/postgres.log` |

資料庫只監聽 `127.0.0.1`，使用 SCRAM 密碼認證並啟用資料頁校驗和。應用帳號不是超級用戶，但具有 `CREATEDB` 權限以便 Django 建立測試資料庫。管理員密碼另存於 `.local/postgres-admin.env`，應用不使用該帳號。初始化腳本把 `.env` 和 `.local/` 的權限限制為目前帳號、SYSTEM 及本機管理員；未額外提供磁碟加密。

**日常操作**：重新開機後先啟動資料庫（未設定開機自動啟動；腳本只管理本專案 `.local/pgdata`）。

```powershell
.\.venv\Scripts\python.exe scripts\postgres.py start
.\.venv\Scripts\python.exe scripts\postgres.py status
.\.venv\Scripts\python.exe scripts\postgres.py stop
.\.venv\Scripts\python.exe manage.py check --database default
.\.venv\Scripts\python.exe manage.py migrate
```

</details>

## 模型配置

網頁上的「分析 AI 請求」、匯入聊天記錄後的分析和真實模型評測需要一個 OpenAI 相容的模型。**預設沒有配置任何模型或金鑰**。

| 變數 | 含義 | 必填 | 預設 |
| --- | --- | --- | --- |
| `SCHOLAR_TRACE_LLM_BASE_URL` | 服務商提供的 OpenAI 相容 API 基礎位址 | 使用模型時必填 | 無 |
| `SCHOLAR_TRACE_LLM_API_KEY` | API 金鑰 | 使用模型時必填 | 無 |
| `SCHOLAR_TRACE_LLM_MODEL` | 模型名稱 | 使用模型時必填 | 無 |
| `SCHOLAR_TRACE_LLM_TIMEOUT` | 單次請求逾時秒數 | 否 | `120` |
| `SCHOLAR_TRACE_RULES_DIR` | 指南規則目錄 | 否 | `rules/` |

**不配置也能用**的功能包括項目管理、手動補記、核查、導出、你的 Agent 經 adapter 提交分析，以及 `--mock` 評測。

**放在哪裡**：

- 本機和 Docker：寫進根目錄的 `.env`（已被 Git 忽略），或在啟動前 `export`。修改後需重啟服務。
- Codespaces：在 GitHub 右上角頭像 → **Settings → Codespaces → Secrets → New secret**，分別新增上表前三個變數，並在「Repository access」選擇本倉庫；有倉庫管理權限時也可在倉庫 **Settings → Secrets and variables → Codespaces** 設定。已在運行的 codespace 需要停止後重新啟動才會讀到新 secret。

金鑰只能放在 `.env` 或 Codespaces secret 中，不要寫進 `.env.example`、程式碼或提交到 Git。評測報告和頁面會把金鑰值替換為 `***`。

**配置示例**（`.env`）：

```bash
# DeepSeek
SCHOLAR_TRACE_LLM_BASE_URL=https://api.deepseek.com
SCHOLAR_TRACE_LLM_API_KEY=<your-api-key>
SCHOLAR_TRACE_LLM_MODEL=deepseek-flash

# OpenAI（GPT-6.2 Sol）
SCHOLAR_TRACE_LLM_BASE_URL=https://api.openai.com/v1
SCHOLAR_TRACE_LLM_API_KEY=<your-api-key>
SCHOLAR_TRACE_LLM_MODEL=gpt-6.2-sol

# 本機 Ollama（金鑰可填任意非空字串）
SCHOLAR_TRACE_LLM_BASE_URL=http://localhost:11434/v1
SCHOLAR_TRACE_LLM_API_KEY=ollama
SCHOLAR_TRACE_LLM_MODEL=qwen2.5:14b

# 本機 vLLM（例如 vllm serve <模型> --port 8001；未設 --api-key 時金鑰填任意字串）
SCHOLAR_TRACE_LLM_BASE_URL=http://localhost:8001/v1
SCHOLAR_TRACE_LLM_API_KEY=EMPTY
SCHOLAR_TRACE_LLM_MODEL=<served-model-name>
```

每個提供方只保留一組。服務用 Chat Completions 介面呼叫模型，固定帶 `response_format={"type": "json_object"}`；GPT-6 系列省略 `temperature`，其他模型使用 `temperature=0`：

- 提供方或模型必須支援 JSON 模式（`json_object`）。上面四種都支援；部分第三方轉發服務或模型不支援，會回錯誤，分析頁顯示呼叫失敗。
- GPT-6 要填具體模型 ID，例如 `gpt-6.2-sol` 或 `gpt-6-luna`，並確認 API 項目有該模型的存取權限。客戶端會自動省略 GPT-6 不接受的 `temperature` 參數；其他不接受此參數的模型仍需另行調整。
- 輸出夾雜 Markdown 代碼塊等雜訊會被清理；校驗失敗時帶錯誤重試一次。

## 使用說明

1. **項目**：「我的項目」→ 填名稱、類型（大作業／論文／學位論文／其他）和課程要求，建立項目。課程要求比指南更嚴時，分析會一併考慮。
2. **分析**：項目頁 →「分析 AI 請求」，輸入你對 AI 的請求原文和工作背景（例如「第 2 節初稿是我自己寫的」），按「開始分析」。也可以由你的 Agent 提交分析（見下節）。
3. **確認**：分析結果頁列出拆分出的每項工作。取消沒有採用的工作；可更正類別、條款、理由和核查項；「部分採用」須把範圍改成實際採用的部分。按「保存為使用記錄」才會正式入庫。
4. **核查**：在記錄詳情逐項勾選核查項，勾選即保存。修改內容、類別、範圍或條款會重設全部核查項。項目頁可篩選「只看待核查」。
5. **導出**：「導出使用說明」預覽，或下載 Markdown／JSON。

沒有經過 Agent 的 AI 工作可用「手動補記」補上。頁面可在簡體和繁體之間切換。

左側「指南條款」可查看目前啟用的完整規則庫，按關鍵詞、使用程度、項目類型或主要工作類別篩選。展開條款可查看指南原文、來源版本與適用範圍；規則整理說明會另行標示，不與指南原文混在一起。

## 匯入聊天工具的對話匯出檔

項目頁或左側導航的「導入聊天記錄」可上傳一份聊天匯出檔。一個會話內可以有多輪問答；系統會保留原文並自動分段，毋須逐輪複製貼上。

1. 上傳 TXT、Markdown、HTML、JSON、JSONL 或 ZIP，先預覽會話、說話人和原始問答。這一步不呼叫模型。
2. 選擇要分析的會話，再按「開始分析所選會話」。系統在背景處理。沒有 AI 回答且所有說話人都已標明的段落會顯示「已跳過」，不呼叫模型。模型確實分析過但未找到學術工作的段落仍顯示「分析完成」。
3. 結果按會話和分析段分組。勾選實際採用的工作、填寫採用範圍，批次保存；不用的候選可以批次忽略。未選擇的活動保持待確認。
4. 保存後沿用原有的逐項核查和 Markdown／JSON 匯出。正式記錄保留來源會話與消息編號，可點回原始問答。

支援常見的 `messages`／`chat_messages` JSON、會話樹的當前分支及 JSONL 消息。其他 JSON 結構會按原文保留並提示核對；純文字無說話人標記時，由模型根據內容判斷。HTML 只讀取文字，不執行腳本。ZIP 優先讀取 `conversations.json`，略過附件及重複頁面。

匯入頁另有「讓自己的 Agent 生成通用導入文件」：可以一鍵複製轉檔指令、下載指令 TXT 或通用 JSON 格式示例，再交給能讀取原始紀錄的 Agent 轉檔。通用格式為 `title`、`source`、`model`、`export_notes` 和 `messages`；消息使用 `id`、`role`、`content`、`timestamp`。指令要求保留可見對話原文與順序，缺失內容不可補寫，未知時間不可用轉檔時間冒充。多個會話可放在 `conversations` 陣列中；`export_notes` 中的缺失或分支說明會保留到預覽頁。範例只說明輸入格式，不代表任何平台的官方原生匯出。

原聊天模型和本次分析模型分開保存；原始時間缺失時，記錄會註明時間未知並暫用匯入時間。沒有實際 AI 回答的請求、非學術閒聊可以不產生候選。AI 分析不等於已採用或已完成人工核查。

**模型設定錯誤時如何繼續**：若服務回報找不到模型或金鑰無效，當前段落會顯示失敗，同一次匯入中尚在排隊的段落會暫停。請核對分析服務的位址、模型名稱與金鑰。使用 [DeepSeek 官方 API](https://api-docs.deepseek.com/zh-cn/) 時，請將舊設定 `deepseek-chat` 改為 `deepseek-flash`，其他服務以各自提供的模型名稱為準。更新環境設定並重啟服務後，在原頁面選擇會話，按「繼續分析／重試失敗段」。已完成及已跳過的段落不會重跑，毋須重新上傳。若只有單段內容出錯，其餘段落會繼續分析。

匯入原文、分析進度及候選保存於 PostgreSQL，服務重啟後仍可查看；相同內容與背景的重複匯入會打開原有結果。分析進程由 Django management command 啟動，不依賴額外的佇列服務；超過 15 分鐘未完成的段落會標為中斷，可再次開始分析。需要手動繼續已排隊的工作時可執行：

```powershell
.\.venv\Scripts\python.exe manage.py process_chat_import <匯入 ID>
```

目前只處理文字內容，圖片、語音、附件和 PDF 不會被轉成聊天文字。單檔最大 10 MiB；ZIP 中待讀文字合計最大 20 MiB、200 個檔案；單次最多 10,000 條消息、300 個分析段。不同工具的特殊匯出格式可能需要改用 TXT／Markdown；請先核對預覽，再開始模型分析。

## 接入自己的 Agent

給宿主 Agent 的使用規則在 [skills/scholar-trace/SKILL.md](skills/scholar-trace/SKILL.md)：Agent 照常完成學術工作，再把本輪工作拆成活動、對照條款寫成分析 JSON，經本地工具提交，並在回覆末尾附上確認頁連結。把這個 skill 安裝到你的 Agent（或放進其指令檔）即可。

服務啟動後，在倉庫根目錄用 adapter（預設連 `http://127.0.0.1:8000`，可用 `--server` 或 `SCHOLAR_TRACE_URL` 指定）：

```bash
.venv/bin/python -m apps.extraction.adapter projects                      # 列出項目
.venv/bin/python -m apps.extraction.adapter rules --project-type paper    # 離線列出可引用條款
.venv/bin/python -m apps.extraction.adapter prompt --project <項目 ID>     # 取得分析指令
.venv/bin/python -m apps.extraction.adapter submit --project <項目 ID> --file analysis.json --agent-name codex
```

`submit` 輸出分析摘要和確認頁連結；校驗失敗時以退出碼 2 列出欄位錯誤，Agent 修正後重新提交。這一流程不需要配置模型。

## 評測

`tests/cases/` 有 10 個端到端測例（欄位與判分規則見 [tests/cases/README.md](tests/cases/README.md)）。每個測例走完整流程：建立項目 → 模型分析 → 校驗 → 模擬用戶確認入庫 → 勾選／修改核查項 → 導出，並自動判分。

**網頁**：頂部導航「分析質量評測」（`/ui/evals/`）列出歷次報告、每個測例的通過趨勢，可點進每次運行查看模型原始輸出、入庫記錄和全部判分項。按「發起評測」選擇測例、重複次數、真實模型或 mock、並發數；同時只允許一個評測，進度頁逐個顯示 PASS／FAIL，完成後跳到新報告。

**命令列**：

```bash
./eval.sh --mock                         # 用 tests/fixtures/rollout/ 的固定輸出，離線執行
./eval.sh --repeat 3 --concurrency 6     # 真實模型，每個測例 3 次
./eval.sh --case case03 --case case07
```

`eval.sh` 把參數原樣傳給 `scripts/run_cases.py`；模型配置從 `.env` 或環境變數讀取（也可用 `SCHOLAR_TRACE_ENV_FILE` 指向倉庫外的設定檔）。評測使用獨立資料庫 `scholar_trace_c`（本機安裝需預先建立；Docker 和 Codespaces 已自動建立），每次執行前清空其中的業務表，不會動到開發資料庫。報告寫入 `reports/rollout_<時間>.md` 和 `.json`；`reports/` 預設不進 Git，最終報告另行提交。

最新報告：10 個測例 × 3 次，**30/30** 通過，見 [reports/rollout_20261117_184817.md](reports/rollout_20261117_184817.md)。

## 開發

```bash
.venv/bin/python manage.py test --noinput
```

測試在獨立的 `test_<資料庫名>` 中執行，不連網，模型以固定輸出代替。同一資料庫同時只宜跑一組測試；多人共用 PostgreSQL 時可用 `POSTGRES_DB=<其他名稱>` 區分測試資料庫。修改模型後執行 `manage.py makemigrations storage` 並提交 migration。

```text
apps/contracts.py        共用資料契約（Pydantic）
apps/storage/            models、資料庫約束、確認入庫與核查服務、導出
apps/extraction/         規則載入、分析指令、輸出校驗、LLM 客戶端、adapter
apps/presentation/       JSON 接口、頁面、評測面板
rules/                   指南條款（JSON）
skills/scholar-trace/    給宿主 Agent 的 skill
scripts/                 評測腳本、Windows PostgreSQL 管理
tests/                   自動化測試與 10 個評測測例
```

資料表為 `projects`、`records`、`record_rules`、`review_items`，欄位與約束見 [PLAN.md 資料庫設計](PLAN.md#資料庫表設計)。寫入請一律經由 `apps/storage/service.py`（人工確認、交易、重試去重、版本鎖定及核查失效都在這裡實作），不要直接呼叫 `model.save()`。

<details>
<summary>JSON 接口</summary>

| 接口 | 用途 |
| --- | --- |
| `GET`／`POST /projects`、`GET /projects/{id}` | 項目列表、新建、讀取 |
| `GET /projects/{id}/analysis-prompt` | 給宿主 Agent 的分析指令 |
| `POST /drafts` | 提交 Agent 分析，校驗並暫存候選 |
| `POST /drafts/analyze` | 傳入 `project_id`、`request`、`context`，由服務端呼叫模型產生候選 |
| `GET /drafts/{operation_id}` | 讀取候選工作 |
| `POST /records/confirm` | 確認採用，建立正式記錄 |
| `GET /projects/{id}/records` | 查詢；參數 `work_type`、`mapping_status`、`review_status`（含 `unchecked`）、`q` |
| `POST /records/manual` | 手動補記 |
| `GET`／`PATCH`／`DELETE /records/{id}` | 讀取、修改（需 `expected_version`）、刪除 |
| `POST /records/{id}/review-items` | 新增核查項 |
| `PATCH`／`DELETE /records/{id}/review-items/{item_id}` | 修改文字／備註或勾選、刪除 |
| `GET /projects/{id}/export?format=markdown｜json` | 導出；加 `download=1` 下載 |

寫入請求須使用 `Content-Type: application/json`。錯誤回覆格式為 `{"error", "message", "errors": [{"loc", "msg"}]}`；版本衝突與重試內容不同回覆 409。

</details>

<details>
<summary>備份與恢復</summary>

Windows 綁定版：

```powershell
.\.venv\Scripts\python.exe scripts\postgres.py backup
```

使用 `pg_dump --format=custom --no-owner` 產生 `data/backups/*.dump`，不把密碼放到命令參數中。其他安裝方式直接用 `pg_dump -Fc`（Docker 見上方「Docker 常用操作」）。備份仍在同一磁碟上，需要防範磁碟損壞時請複製到另一個儲存位置。請勿直接刪除 `.local/pgdata` 或複製運行中的資料檔代替備份。

恢復時先建立另一個空資料庫，用同版本或相容版本的 `pg_restore --no-owner --no-privileges` 匯入；驗證資料後再決定是否切換 `.env`，不要直接覆蓋目前資料庫。

</details>

<details>
<summary>容器與 Codespaces 開關</summary>

預設設定只連本機 PostgreSQL（`127.0.0.1`、`localhost`、`::1`），只接受發往 localhost 的請求。`docker-compose.yml` 和 `.devcontainer/` 設定了 `SCHOLAR_TRACE_ALLOW_CONTAINER_HOSTS=1`，此時資料庫主機可為 compose 服務 `db`，並接受 Codespaces 轉發網域 `*.app.github.dev`（含 CSRF 來源）。本機安裝不要設定這個變數。

</details>

## 已知限制

- 單機使用，沒有登入和權限控制；不要把服務暴露到公網。Docker 只綁定 `127.0.0.1`，Codespaces 轉發埠預設為私有。
- 單次請求分析與 Agent 提交的未確認草稿只存在服務程序記憶體中，重啟後需重新提交；聊天檔案匯入的原文、進度及候選已持久化至資料庫。
- 內建規則只收錄清華大學人工智能學院 AI 使用指南；其他指南需自行整理成 `rules/*.json`。
- 網頁由 Django 開發伺服器提供，適合本機演示，不適合正式部署。
