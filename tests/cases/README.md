# 端到端评估 case

每个 `caseNN_*.json` 描述一次完整流程：用真实 LLM 分析请求 → 本地校验 → 模拟用户确认 → 勾选核查 → 导出，并自动判分。条款 ID 均来自 `rules/tsinghua_ai_guide.json`。

| case | 考点 |
| --- | --- |
| case01 | 基线：单项润色，全部采用，全部勾选后导出 |
| case02 | PLAN「一個完整任務」：文献对比 + 第 2 节润色，拒绝文献对比，只部分采用润色 |
| case03 | 一句口语化请求包含画图脚本、章节润色、外文翻译三项，要拆对；各记录核查状态独立 |
| case04 | 外文文献翻译（阅读用），不能当润色；核查项提醒核对术语/数字 |
| case05 | 课程大作业的数据加载代码：教学篇「辅助性代码编写」，不能判成代写；勾选后取消勾选 |
| case06 | 问卷统计分析：「实验数据分析」（谨慎使用），允许拆成两条 |
| case07 | 用途不明、无材料的「写一段介绍」，应标 `needs_context`；确认时用户补充背景并更正 |
| case08 | 投稿 cover letter，指南未覆盖，应标 `unmatched` 且不引用任何条款 |
| case09 | 「改写成完整几段」实为起草原创方法段（限制使用）；「整理思路」是构思 |
| case10 | 课程要求比指南严（禁止生成/扩写正文）；修改备注不影响核查，修改采用范围后核查重置 |

## 顶层字段

| 字段 | 含义 |
| --- | --- |
| `id` / `title` / `description` | 标识与考点说明，不参与判分 |
| `project` | 运行前创建的项目（`name`、`project_type`、`requirements`） |
| `request` | 用户对 Agent 说的原话，原样传给提取模块 |
| `context` | Agent 当时掌握的工作背景，作为工作背景传入 |
| `expected` | 对模型分析结果（校验通过后的候选活动）的期望 |
| `confirmation` | 模拟用户确认 |
| `expected_after_confirm` | 确认入库后的期望 |
| `review_steps` | 之后依次执行的核查、修改、导出步骤及断言 |

## expected：分析结果判分

**活动数**：`activity_count.min ≤ 实际候选数 ≤ activity_count.max`，否则记「拆分错误」。

**对齐**：用每条期望的 `match_hint`（关键词列表，大小写不敏感的子串匹配）去匹配模型活动的 `work_summary` + `suggested_scope` + `reason`，命中关键词数作为得分，做一对一最大匹配（得分为 0 的不配对）。

- 期望活动没有配上任何模型活动：记「漏项」，该期望的其他判分项全部算错。
- 模型活动没有配上任何期望活动：记「多拆」（`activity_count` 允许时不算错，但不会被确认）。
- `allow_split: true`（可选，默认 false）：这条期望可以对应多个模型活动（如 case06 把描述统计和检验拆开）。所有对应的模型活动都逐一按下面的规则判 `work_type` / `mapping_status` / 禁引；`required_rule_ids` 只需在它们的条款并集中出现即可。

**逐项判分**（每个已对齐的模型活动）：

| 字段 | 判分 |
| --- | --- |
| `work_type` | 模型的 `work_type` 在列表中即正确（列表里有多个值表示可接受的歧义） |
| `mapping_status` | 模型的 `mapping_status` 在列表中即正确 |
| `required_rule_ids` | 必须全部出现在模型 `matched_rule_ids` 中，缺一条记「漏引」。仅当模型的 `mapping_status` 为 `matched` 时检查；期望允许 `needs_context` 且模型给了 `needs_context` 时不检查 |
| `acceptable_rule_ids` | 可以出现、也可以不出现 |
| 其他条款 | 不在 `required ∪ acceptable` 中的条款每条记一次「错引」 |
| `forbidden_rule_ids` | 是错引中的严重错误（如把起草判成润色、把辅助代码判成代写），单独统计；不在 forbidden 里的错引仍然是错引 |
| `must_mention`（可选） | 二维列表；每一组至少有一个关键词出现在该活动的 `reason` 或任一 `review_items[].text` 中，否则记「缺少提醒」。用于检查核查项/理由是否点到关键风险（如 case10 的课程限制） |

`mapping_status` 只允许 `unmatched` 的期望，`required` 和 `acceptable` 都为空，模型引用任何条款（包括 `principle.*`）都算错引。

## confirmation：模拟用户确认

- `adopt[]`：`activity` 是 `expected.activities` 的下标，指向与之对齐的模型活动（`allow_split` 时指向全部对齐的模型活动，每条都用同一组参数确认）。
  - `adoption_extent`：`full` / `partial`。
  - `adopted_scope`：写入记录的实际采用范围。
  - `overrides`：用户在确认面板上的更正，键与模型输出一致（`work_type`、`mapping_status`、`matched_rule_ids`、`reason`、`work_summary`）；空对象表示原样采用。
- `reject[]`：不采用的期望活动下标。
- 未对齐任何期望的模型活动（多拆的）一律视为不采用。
- 若某条 `adopt` 指向的期望活动漏项，确认步骤无法执行，case 判失败，后续步骤不再运行。

## expected_after_confirm

| 字段 | 判分 |
| --- | --- |
| `record_count` | 项目下正式记录数；整数为精确值，`{"min","max"}` 为范围 |
| `review_status` | 每条记录的核查状态（`not_configured` / `pending` / `in_progress` / `completed`）；字符串为唯一值，列表为可接受值。确认后不得出现已勾选项 |
| `records[]`（可选） | 按 `activity` 找到对应记录后检查：`work_type`、`mapping_status` 精确相等；`rule_ids_include` 中的条款都在 `record_rules` 里；`rule_count` 为条款数精确值 |

## review_steps

按顺序执行。`record` 是记录下标，按 `confirmation.adopt` 的顺序编号（从 0 开始）；`allow_split` 产生多条记录时，这几条依次占用连续下标。

| 步骤 | 含义 |
| --- | --- |
| `{"record": i, "check": "all"}` | 勾选第 i 条记录的全部核查项 |
| `{"record": i, "check": [p, ...]}` | 勾选指定 position 的核查项；某 position 不存在时改为勾选第 p 个（按 position 排序） |
| `{"record": i, "uncheck": [p, ...]}` | 取消勾选，规则同上 |
| `{"record": "all", "check": ...}` | 对确认后的每一条记录执行同样的勾选/取消勾选；用于 `allow_split` 的 case，拆分出的记录也会被勾选 |
| `{"record": i, "expect_status": s}` | 断言第 i 条记录的核查状态 |
| `{"expect_status": s}` | 断言所有记录的核查状态都为 s |
| `{"patch_record": i, "fields": {...}, "expect_status": s}` | 通过修改接口（带当前 `expected_version`）更新记录字段，成功后断言核查状态。按 PLAN：改 `note` 等不影响核查；改 `work_summary`、`work_type`、`adopted_scope`、`adoption_extent`、`mapping_status`、`reason`、条款引用时全部核查项重置为未勾选（→ `pending`） |
| `{"export": "markdown" \| "json", "expect_contains": [...]}` | 导出项目使用说明，断言每个字符串都出现在导出内容中 |

核查项文字由模型生成，数量不固定；`check: [0]` 后期望 `in_progress` 的步骤要求该记录至少有 2 个核查项，只有 1 个时该断言改为期望 `completed` 并在报告里注明。记录没有核查项（`not_configured`）时，勾选步骤跳过，对应的 `expect_status` 断言判失败——case 只在可接受 `not_configured` 的地方（case07、case08）不安排勾选步骤。

## 汇总指标

- 拆分：`activity_count` 通过率、漏项数、多拆数。
- 分类：`work_type` 正确率（对应 PLAN 的工作类别召回率目标 ≥ 95%）。
- 条款：`required` 命中率、错引数（其中 forbidden 数）；条款匹配准确率 = 无漏引且无错引的活动数 / 已对齐活动数（目标 ≥ 90%）。
- 流程：确认后断言与 `review_steps` 断言的通过数。

## 报告中的 transcript

`scripts/run_cases.py` 的报告 JSON 里，每次运行（`results[]`）带一个 `transcript` 字段：按发生顺序排列的步骤列表，供评测页面像聊天记录一样回放。每一步：

```json
{"step": 1, "role": "system|user|assistant|validator|sim_user|app",
 "kind": "prompt|request|response|validation|confirm|records|review|export",
 "content": "原文或一句话描述", "data": {} , "ok": true, "check_names": ["..."], "ts": "ISO 8601"}
```

| role / kind | 内容 |
| --- | --- |
| `system` / `prompt` | 发给模型的 system 消息原文 |
| `user` / `request` | 发给模型的 user 消息原文（项目背景 + 用户请求）；校验失败重试时，回传给模型的校验错误也是一条 `user/request`，`data` 为 `{"correction": true, "attempt": n}` |
| `assistant` / `response` | 模型回复原文，`data` 为解析出的 JSON（解析失败为 `null`）；重试时每一轮一条 |
| `validator` / `validation` | 每轮校验结果，`ok` 为是否通过，`data` 为 `{"attempt", "ok", "errors"}` |
| `sim_user` / `confirm` | 模拟用户的确认，例如「采用第 2 项（部分采用，范围『第 2 節前兩段』），不采用第 1 项」；`data` 含 `adopt`（`activity_index` 为分析结果中的 0 起下标）、`reject`、`not_adopted` |
| `app` / `records` | 入库结果，`data.records` 为记录摘要 |
| `sim_user` / `review` | 每个 `review_steps` 的动作（勾选、取消、修改记录、查看状态、导出），`data` 含原步骤 |
| `app` / `review`、`app` / `export` | 系统回应：核查状态变化，或导出内容（`content` 为导出全文） |

`check_names` 是这一步产生的判分检查名，与 `checks[].name` 一致：分析判分挂在最后一轮 `assistant/response`，`analysis.valid` 挂在最后一轮 `validation`，`confirm.saved` 与 `after_confirm.*` 挂在 `app/records`，`review_steps[i].*` 挂在第 i 步的 app 回应，运行异常记为一条带 `runner.exception` 的 app 步骤。`ok` 是这些检查的汇总（全部通过为 `true`），没有检查时为 `null`（`validation` 步骤始终为校验结果）。mock 模式同样生成 transcript，模型回复取自 fixture。报告写出前会把 API key 和 base URL 替换为 `***`，transcript 也在其中。
