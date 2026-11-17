# ScholarTrace

在用戶既有的 AI Agent 上增加學術用途分析、採用確認、使用記錄與人工核查功能。完整設計見 [PLAN.md](PLAN.md)。

目前已實作 **Django + PostgreSQL 資料庫基礎**：四個模型、資料庫約束與索引、初始 migration、本機資料庫管理腳本和完整性測試。提取、採用確認服務、修改／核查服務與展示介面尚未實作。

## 業務資料表

| 表 | Django model | 用途 |
| --- | --- | --- |
| `projects` | `Project` | 大作業、論文、學位論文等項目與具體要求 |
| `records` | `UsageRecord` | 用戶確認實際採用的一項 AI 工作、採用範圍及時間 |
| `record_rules` | `RecordRule` | 當時引用的條款、規則版本與原文快照 |
| `review_items` | `ReviewItem` | 逐項核查文字、顯示順序、勾選狀態與時間 |

一個項目有多筆記錄；每筆記錄可引用多個條款，並有多項核查事項。Django 另建立 `django_migrations` 追蹤結構版本。各表欄位、列舉值與約束詳見 [資料庫設計](PLAN.md#資料庫表設計)，實作見 [models.py](apps/storage/models.py)。

資料庫設定 UUID 主鍵、外鍵、必填文字檢查、列舉檢查、唯一約束、正數版本和勾選時間一致性。時間使用 `timestamptz`，Django 啟用時區支援。已有記錄的項目不能經 ORM 刪除；經 ORM 刪除記錄會連同其條款和核查項一起刪除。

**應用層邊界：**資料表不會自行判斷用戶是否真的確認，也不會透過跨表 CHECK 判斷匹配條款數量。後續確認／修改服務需按 PLAN.md 實作人工確認、交易、重試去重、版本鎖定及核查失效規則。不要把直接呼叫 `model.save()` 當成完整確認流程。模型的 `full_clean()` 可做文字整理與欄位校驗；`save()` 和 `QuerySet.update()` 不會自動呼叫它，更新服務亦須明確維護 `updated_at`。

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

`-Port` 只在新建環境時寫入 `.env`。已有環境若指定不同埠，腳本會停止並保留原設定。成功後顯示 `Setup complete`；目前只建立資料庫，尚未提供可開啟的網頁介面。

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

目前沒有 HTTP API、管理後台或正式使用資料。初始化不會灌入虛構的學術使用記錄。

## 測試

先啟動 PostgreSQL，再執行：

```powershell
.\.venv\Scripts\python.exe manage.py test apps.storage.tests --noinput
```

測試在獨立的 `test_scholar_trace` 中執行，完成後由 Django 刪除測試資料庫。14 項測試涵蓋關聯保存、部分採用、多活動分組、條款快照、資料庫約束、孤兒外鍵、刪除保護及交易回滾。人工確認等服務流程在實作時另外測試。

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
