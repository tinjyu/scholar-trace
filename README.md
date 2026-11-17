# ScholarTrace

在用戶既有的 AI Agent 上增加學術用途分析、採用確認、使用記錄與人工核查功能。完整設計見 [PLAN.md](PLAN.md)。

目前已實作可演示的 MVP：

- **存儲**：Django + PostgreSQL 四個模型、約束與索引；確認入庫（單一交易、重試去重、內容不同回覆衝突）、手動補記、帶 `expected_version` 的修改、核查項增刪改與勾選、核查失效規則、按項目／類別／核查狀態查詢、Markdown／JSON 導出（`apps/storage/service.py`）。
- **提取**：載入 `rules/*.json` 指南規則、產生分析指令、校驗 Agent 輸出（條款 ID 必須在規則庫中，回報具體欄位錯誤）、補齊 ID 與規則版本形成 `DraftBatch`（暫存於服務記憶體）、OpenAI 相容 LLM 客戶端，以及給宿主 Agent 呼叫的本地工具 `apps/extraction/adapter.py`。
- **展示**：PLAN.md「本地接口草案」的 JSON 接口，另加 `POST /drafts/analyze`；Django Templates 頁面：項目列表／新建、記錄列表與篩選、本次分析確認面板、記錄詳情與核查面板（勾選即保存）、手動補記、導出。
- 共用資料契約見 `apps/contracts.py`（Pydantic）。

## 業務資料表

| 表 | Django model | 用途 |
| --- | --- | --- |
| `projects` | `Project` | 大作業、論文、學位論文等項目與具體要求 |
| `records` | `UsageRecord` | 用戶確認實際採用的一項 AI 工作、採用範圍及時間 |
| `record_rules` | `RecordRule` | 當時引用的條款、規則版本與原文快照 |
| `review_items` | `ReviewItem` | 逐項核查文字、顯示順序、勾選狀態與時間 |

一個項目有多筆記錄；每筆記錄可引用多個條款，並有多項核查事項。Django 另建立 `django_migrations` 追蹤結構版本。各表欄位、列舉值與約束詳見 [資料庫設計](PLAN.md#資料庫表設計)，實作見 [models.py](apps/storage/models.py)。

資料庫設定 UUID 主鍵、外鍵、必填文字檢查、列舉檢查、唯一約束、正數版本和勾選時間一致性。時間使用 `timestamptz`，Django 啟用時區支援。已有記錄的項目不能經 ORM 刪除；經 ORM 刪除記錄會連同其條款和核查項一起刪除。

**應用層邊界：**資料表不會自行判斷用戶是否真的確認，也不會透過跨表 CHECK 判斷匹配條款數量。這些規則由 `apps/storage/service.py` 按 PLAN.md 實作（人工確認、交易、重試去重、版本鎖定及核查失效）；寫入請一律經由該服務，不要把直接呼叫 `model.save()` 當成完整確認流程。模型的 `full_clean()` 可做文字整理與欄位校驗；`save()` 和 `QuerySet.update()` 不會自動呼叫它，更新服務亦須明確維護 `updated_at`。

## Windows 本機初始化

需要 **64 位 Windows、64 位 Python 3.11–3.14**，首次安裝時需要網絡。不需預先安裝 PostgreSQL，也不需手動啟用虛擬環境。Clone 後進入專案根目錄，在 PowerShell 或命令提示字元執行：

```powershell
.\set_up.bat
```

入口 `set_up.bat` 會呼叫 `scripts/setup-local-db.ps1`，自動尋找可用的 Python，建立獨立 `.venv`、安裝 requirements、下載 [EDB 官方 PostgreSQL 二進位包](https://www.enterprisedb.com/download-postgresql-binaries)、初始化 PostgreSQL 17.12、產生本機 `.env`、建立資料庫和專用帳號，再執行 migrations 與 Django 檢查。只提取伺服器、客戶端工具與依賴；不安裝 Windows 系統服務。首次下載約 370 MiB，之後一般啟動與資料讀寫在本機進行。

同一指令可重複執行：保留 `.env` 密碼和已存在的資料，重用虛擬環境及 PostgreSQL 安裝，套用尚未執行的 migrations。組員 pull 更新後也可重跑。執行失敗會傳回非零退出碼並指出失敗步驟；修正後重跑即可。

需要同時執行資料庫測試時：

```powershell
.\set_up.bat -RunTests
```

首次安裝時若預設 `55432` 埠被佔用，可指定其他埠：

```powershell
.\set_up.bat -Port 55433
```

`-Port` 只在新建環境時寫入 `.env`。已有環境若指定不同埠，腳本會停止並保留原設定。成功後顯示 `Setup complete`；之後按「啟動與演示」執行 `manage.py runserver` 開啟網頁介面（Windows 下把 `.venv/bin/python` 換成 `.\.venv\Scripts\python.exe`）。

預設連線與檔案位置：

| 設定 | 值 |
| --- | --- |
| Host | `127.0.0.1` |
| Port | `55432` |
| Database | `scholar_trace` |
| User | `scholar_trace` |
| Password | 在本機 `.env`，自動隨機產生 |
| PostgreSQL binaries | `.local/pgsql/` |
| 資料庫實際資料 | `.local/pgdata/` |
| 資料庫日誌 | `.local/postgres.log` |

資料庫只監聽 `127.0.0.1`，使用 SCRAM 密碼認證並啟用資料頁校驗和。應用帳號不是 PostgreSQL 超級用戶；為便於 Django 建立獨立測試資料庫，開發帳號具有 `CREATEDB` 權限。管理員密碼另存於 `.local/postgres-admin.env`，應用不使用該帳號。

`.env`、`.local/`、`.venv/` 和 `data/` 均被 Git 忽略。初始化腳本限制 `.env` 和 `.local/` 的 Windows 權限為目前帳號、SYSTEM 及本機管理員。請勿提交密碼或本機資料；目前未額外提供磁碟加密。

若已有本機 PostgreSQL，可自行建立資料庫與帳號，複製 `.env.example` 為 `.env` 後填寫真實連線資料；建立 Python 虛擬環境、安裝 `requirements.txt`，直接執行 `manage.py migrate`，無需使用綁定版安裝腳本。

## 日常操作

重新開機後，從專案根目錄啟動資料庫：

```powershell
.\.venv\Scripts\python.exe scripts\postgres.py start
```

狀態與停止：

```powershell
.\.venv\Scripts\python.exe scripts\postgres.py status
.\.venv\Scripts\python.exe scripts\postgres.py stop
```

目前未設定隨開機自動啟動。腳本只管理本專案 `.local/pgdata` 的 PostgreSQL。

檢查、更新結構及開啟 ORM 互動環境：

```powershell
.\.venv\Scripts\python.exe manage.py check --database default
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py shell
```

修改模型後，產生並提交新的 migration，讓其他組員可重建相同結構：

```powershell
.\.venv\Scripts\python.exe manage.py makemigrations storage
.\.venv\Scripts\python.exe manage.py migrate
```

初始化不會灌入虛構的學術使用記錄。啟動網頁介面見下方「Linux／既有 PostgreSQL」與「啟動與演示」。

## 測試

先啟動 PostgreSQL，再執行全部測試：

```powershell
.\.venv\Scripts\python.exe manage.py test --noinput
```

Linux：`.venv/bin/python manage.py test --noinput`。

測試在獨立的 `test_scholar_trace` 中執行，完成後由 Django 刪除測試資料庫；測試不連網，LLM 以固定輸出代替。涵蓋：

| 目錄 | 內容 |
| --- | --- |
| `apps/storage/tests/` | 資料庫約束、孤兒外鍵、刪除保護、交易回滾 |
| `tests/unit/` | Pydantic 契約、列舉值與 Django choices 一致 |
| `tests/workflow/` | 確認入庫、部分採用必須填範圍、重試去重與衝突、修改與核查失效、版本衝突（含真實並發交易）、進度狀態、導出 |
| `tests/extraction/` | 規則載入與項目類型篩選、分析指令、輸出清理與校驗、草稿、LLM 重試、adapter CLI |
| `tests/presentation/` | 全部 JSON 接口與頁面操作 |

同一資料庫同時只宜跑一組 Django 測試；多人或多個程序同時執行會爭用 `test_scholar_trace`。

## Linux／既有 PostgreSQL

不使用 `set_up.bat` 時，自行準備 PostgreSQL（本機安裝或容器均可，只能監聽本機地址），建立資料庫與具 `CREATEDB` 權限的帳號，然後：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env          # 填寫 DJANGO_SECRET_KEY、POSTGRES_* 實際值
.venv/bin/python manage.py migrate
.venv/bin/python manage.py check --database default
```

例如用 Docker 跑 PostgreSQL 16：

```bash
docker run -d --name scholar-trace-pg -p 127.0.0.1:55439:5432 \
  -e POSTGRES_USER=scholar_trace -e POSTGRES_PASSWORD=<密碼> -e POSTGRES_DB=scholar_trace postgres:16
```

`.env` 中對應填 `POSTGRES_PORT=55439`。容器內的 `POSTGRES_USER` 為超級用戶，已能建立測試資料庫。

### LLM 環境變數

`POST /drafts/analyze`、分析頁面與評測腳本用一個 OpenAI 相容的模型模擬宿主 Agent。設定只從環境變數讀取，**不要把金鑰寫進 `.env.example` 或提交到 Git**：

| 變數 | 說明 |
| --- | --- |
| `SCHOLAR_TRACE_LLM_BASE_URL` | OpenAI 相容 API 位址，例如 `https://<host>/v1` |
| `SCHOLAR_TRACE_LLM_API_KEY` | API 金鑰 |
| `SCHOLAR_TRACE_LLM_MODEL` | 模型名稱 |
| `SCHOLAR_TRACE_LLM_TIMEOUT` | 選填，單次請求逾時秒數，預設 120 |
| `SCHOLAR_TRACE_RULES_DIR` | 選填，規則目錄，預設 `rules/` |

建議把前三項寫在倉庫外的腳本（例如 `~/.config/scholar_trace/env.sh`），啟動前 `source`。模型須支援 `response_format={"type": "json_object"}`；輸出若夾雜 Markdown 代碼塊或 `<byte>` 之類雜訊會被清理，校驗失敗時帶錯誤重試一次。不設定 LLM 也能使用：宿主 Agent 經 adapter 提交分析、手動補記、核查與導出都不需要 LLM。

## 啟動與演示

```bash
source ~/.config/scholar_trace/env.sh     # 只有使用分析頁面時需要
.venv/bin/python manage.py runserver 127.0.0.1:8000
```

`DJANGO_DEBUG=true` 時由 runserver 提供本地 CSS／JS；頁面不使用 CDN。開啟 <http://127.0.0.1:8000/>：

1. 「新建項目」：填名稱、類型和課程要求。
2. 項目頁 →「分析一次 AI 請求」：輸入例如「整理所提供文獻的對比，並潤色已完成的論文第 2 節」與工作背景，等待模型分析。
3. 確認面板：取消不採用的工作；可更正類別、條款、理由與核查項；選「部分採用」時須把範圍改為實際部分（例如「第 2 節前兩段」），再按「確認入庫」。
4. 記錄詳情：逐項勾選核查項，勾選即保存，標題顯示「已檢查 1／2 項」；修改內容、類別、範圍或條款會重設全部核查項。
5. 項目頁用「只看待核查」篩選剩餘事項，最後「預覽使用說明」或下載 Markdown／JSON。

另可「手動補記」未經 Agent 接入的 AI 工作。未確認的候選分析只保存在服務程序記憶體中，重啟後需重新提交。

### 宿主 Agent 接入

服務啟動後，宿主 Agent 用 adapter 取得分析指令並提交結果（預設連 `http://127.0.0.1:8000`，可用 `--server` 或 `SCHOLAR_TRACE_URL` 指定）：

```bash
.venv/bin/python -m apps.extraction.adapter projects
.venv/bin/python -m apps.extraction.adapter prompt --project <項目 ID>
.venv/bin/python -m apps.extraction.adapter rules            # 離線列出可引用的條款
.venv/bin/python -m apps.extraction.adapter submit --project <項目 ID> --file analysis.json --agent-name codex
```

`submit` 輸出分析摘要和確認頁連結；校驗失敗時以退出碼 2 列出欄位錯誤，Agent 修正後重新提交。給宿主 Agent 的使用規則見 `skills/scholar-trace/SKILL.md`。

### JSON 接口

| 接口 | 用途 |
| --- | --- |
| `GET`／`POST /projects`、`GET /projects/{id}` | 項目列表、新建、讀取 |
| `GET /projects/{id}/analysis-prompt` | 給宿主 Agent 的分析指令 |
| `POST /drafts` | 提交 Agent 分析，校驗並暫存候選 |
| `POST /drafts/analyze` | 傳入 `request`、`context`，由服務端呼叫 LLM 產生草稿（演示用） |
| `GET /drafts/{operation_id}` | 讀取候選工作 |
| `POST /records/confirm` | 確認採用，建立正式記錄 |
| `GET /projects/{id}/records` | 查詢；參數 `work_type`、`mapping_status`、`review_status`（含 `unchecked`）、`q` |
| `POST /records/manual` | 手動補記 |
| `GET`／`PATCH`／`DELETE /records/{id}` | 讀取、修改（需 `expected_version`）、刪除 |
| `POST /records/{id}/review-items` | 新增核查項 |
| `PATCH`／`DELETE /records/{id}/review-items/{item_id}` | 修改文字／備註或勾選、刪除 |
| `GET /projects/{id}/export?format=markdown｜json` | 導出；加 `download=1` 下載 |

寫入請求須使用 `Content-Type: application/json`。錯誤回覆格式為 `{"error", "message", "errors": [{"loc", "msg"}]}`；版本衝突與重試內容不同回覆 409。

### 評測案例

`tests/cases/` 有 10 個端到端案例（欄位與判分規則見 [tests/cases/README.md](tests/cases/README.md)）。`scripts/run_cases.py` 對每個案例走完整流程：建立項目 → LLM 分析 → 校驗 → 按案例模擬用戶確認入庫 → 勾選／修改核查項 → 導出，並對照期望自動判分。

```bash
source ~/.config/scholar_trace/env.sh                        # 真實 LLM 需要
.venv/bin/python scripts/run_cases.py --repeat 3 --concurrency 6
.venv/bin/python scripts/run_cases.py --mock                 # 用 tests/fixtures/rollout/ 固定輸出離線執行
.venv/bin/python scripts/run_cases.py --case case03 --case case07
```

倉庫根目錄的 `eval.sh` 是同一腳本的快捷方式：`~/.config/scholar_trace/env.sh` 存在時先 `source` 它，再把參數原樣傳給 `run_cases.py`：

```bash
./eval.sh --mock
./eval.sh --repeat 3 --concurrency 6
./eval.sh --case case01
```

**網頁評測面板**：服務啟動後開啟 <http://127.0.0.1:8000/ui/evals/>（頂部導航「評測」；遠端伺服器可用 `ssh -L 8000:127.0.0.1:8000 <host>` 轉發）。

- 列出 `reports/` 下全部報告（新的在前）：模式、模型、重複次數、總通過數和 case × 次的 PASS／FAIL 矩陣。報告詳情有匯總指標；點進每次運行可看測例、模型原始輸出、解析後的活動、模擬確認後入庫的記錄、全部判分檢查（失敗項在前並高亮）和導出內容。
- 「測例」頁 `/ui/evals/cases/` 列出 10 個案例的標題、考點和請求原文。
- 「發起評測」表單：選 case、重複次數、真實模型／mock、並發數；服務在背景啟動 `scripts/run_cases.py`（固定 `--db scholar_trace_c`），同時只允許一個評測。進度頁 `/ui/evals/run/` 逐個顯示 PASS／FAIL，完成後自動跳到新報告。真實模型讀取 runserver 程序的 LLM 環境變數，未設定時頁面會提示，需先 `source ~/.config/scholar_trace/env.sh` 再啟動 runserver。子程序輸出記錄在 `data/evals/`。

頁面只讀取 `reports/rollout_<時間>.json`（檔名按白名單校驗）；報告寫入及頁面顯示時都會把 `SCHOLAR_TRACE_LLM_API_KEY` 的值替換為 `***`。

腳本使用獨立資料庫 `--db`（預設 `scholar_trace_c`，需預先建立），每次執行前清空業務表，不會連到開發資料庫 `scholar_trace`。報告寫入 `reports/rollout_<時間>.md` 和 `.json`（JSON 含模型原始輸出）；`reports/` 預設不進 Git，最終報告另行提交。

## 備份

```powershell
.\.venv\Scripts\python.exe scripts\postgres.py backup
```

使用 `pg_dump --format=custom --no-owner` 產生 `data/backups/*.dump`，不把密碼放到命令參數中。備份仍在同一磁碟上；需要防範磁碟損壞時，請把備份複製到自己管理的另一個儲存位置。請勿直接刪除 `.local/pgdata` 或用複製運行中資料檔的方式替代備份。

恢復時先用本機帳號建立另一個空資料庫，並使用同版本或相容版本的 `pg_restore --no-owner --no-privileges` 匯入；先驗證資料，再決定是否切換 `.env`。不要直接把備份覆蓋到目前資料庫。

## 參考

- [Django 5.2 與 Python 版本](https://docs.djangoproject.com/en/5.2/faq/install/)
- [Django 資料庫約束](https://docs.djangoproject.com/en/5.2/ref/models/constraints/)
- [PostgreSQL initdb](https://www.postgresql.org/docs/17/app-initdb.html)
- [清華大學人工智能學院 AI 使用指南](https://collegeai.tsinghua.edu.cn/pdf/GuidelinesforAIUse.pdf)
