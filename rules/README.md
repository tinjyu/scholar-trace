# 指南规则库

`tsinghua_ai_guide.json` 整理自《清华大学人工智能学院 AI 使用指南（2026 年版）》
（<https://collegeai.tsinghua.edu.cn/pdf/GuidelinesforAIUse.pdf>，PDF 共 16 页对开版面，正文页码 1–25）。

## 字段

| 字段 | 含义 |
| --- | --- |
| `rule_set_id` / `version` | 规则集 ID 与版本；`version` 写入 `record_rules.rule_version` |
| `rule_id` | 系统内部稳定 ID，`<领域>.<场景>`：`principle.*` 基本原则，`course.*` / `project.*` / `exam.*` 教学篇学生部分，`research.*` / `theory.*` / `experiment.*` / `writing.*` / `review.*` / `rebuttal.*` / `presentation.*` 科研篇 |
| `title` | 指南中的条目名称 |
| `usage_level` | 指南给出的使用程度：充分使用 / 鼓励使用 / 适度使用 / 谨慎使用 / 限制使用 / 禁止使用；基本原则为空 |
| `text` | 条款原文，逐字摘录 |
| `source_ref` | 篇章 · 小节 · 等级「条目」（正文页码） |
| `applies_to_work_types` | 本工具的 `work_type`，供匹配时缩小候选；不是硬性限制 |
| `applies_to_project_types` | 教学篇条款为 `["coursework"]`；科研篇与基本原则为 `[]`（都适用） |
| `notes` | 整理说明 |

## 整理方式

- 粒度：指南中每个「•」条目一条规则，加上可单独引用的基本原则（审核责任、诚信披露、独立判断、遵循已明确规定的使用规范、分级为原则性建议）。
- 通用原则挂到所有 `work_type`，但只作为补充依据：一项工作只命中通用原则、没有具体场景条款时，应标 `unmatched`（或 `needs_context`），不要用通用原则充当匹配。
- 未收录：教学篇「1. 教师教学」（教师备课、讲授、批改等，与学生/研究者记录无关）；动态演进原则中关于指南修订机制的段落；风险分类说明；附录 Checklist（PDF 中该页无可提取文字）。
- 指南没有面向学生的独立「数据隐私」条款，隐私只出现在教师侧条款和分级表的风险描述中，因此未单列。
- 原文文字：仅去除 PDF 排版产生的换行、页眉页码和中文字符间的多余空格，其余照录（包括原文笔误，如「提交给人 AI」）。
- 页码：PDF 为对开双页，同一版面内无法区分左右页时写成范围（如 p.20–21）。

## 来源获取与更新

本次整理时，本机网络直连该 PDF 失败（代理 503 / 403），文字通过 `https://r.jina.ai/<PDF URL>` 取得同一官方 URL 的 PDF 文本层，并与搜索引擎收录的原文片段核对一致。若能直接下载 PDF，建议用 `pdftotext -layout` 复核一次。

更新版本：

1. 下载新版 PDF 并提取文字（pdftotext 或上面的方式），保存到工作目录以外的临时目录。
2. `python3 -I rules/tools/normalize_guide_text.py <提取文本> > /tmp/norm.txt`（脚本按 jina 输出格式写，换成 pdftotext 时需调整页眉去除规则）。
3. 检查条目增删，修改 `rules/tools/build_tsinghua_rules.py` 中的 `specs` 和 `version`，运行 `python3 -I rules/tools/build_tsinghua_rules.py /tmp/norm.txt rules/tsinghua_ai_guide.json`；找不到条目时脚本会报错。
4. 已存在的 `rule_id` 保持不变；条款删除时不要复用旧 ID。历史记录使用 `record_rules` 中的快照，更新规则文件不影响已保存记录。
