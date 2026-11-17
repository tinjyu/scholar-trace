import json, re, sys
norm = open(sys.argv[1], encoding='utf-8').read()
ALL = ["literature_review","idea_development","data_analysis","code_assistance","text_drafting","text_polishing","translation","other","unclassified"]
LV = {"充分":"充分使用","鼓励":"鼓励使用","适度":"适度使用","谨慎":"谨慎使用","限制":"限制使用","禁止":"禁止使用"}

def between(a, b):
    i = norm.index(a); j = norm.index(b, i + len(a))
    return norm[i:j].strip()

def bullet(name, after=None):
    start = norm.rindex(after) if after else 0
    k = norm.index("• " + name + "：", start)
    # verify unique within section
    end = norm.index("\n", k)
    # level = nearest preceding level header
    head = [m for m in re.finditer(r"^(充分|鼓励|适度|谨慎|限制|禁止)使用（", norm[:k], re.M)][-1]
    return norm[k+2:end].strip(), LV[head.group(1)]

rules = []
def P(rid, title, text, ref, wts=ALL, pts=(), notes=""):
    rules.append(dict(rule_id=rid, title=title, usage_level="", text=text, source_ref=ref,
                      applies_to_work_types=list(wts), applies_to_project_types=list(pts), notes=notes))

PRINCIPLE_NOTE = "通用原则：可与具体场景条款一并引用；不应单独作为工作的匹配依据（规则未覆盖的工作应标 unmatched）。"
P("principle.responsibility", "审核责任原则：强调人作为研究主体",
  between("学院作为教学科研机构", "二、诚信披露原则"), "基本原则 · 一、审核责任原则（p.2）", notes=PRINCIPLE_NOTE)
P("principle.disclosure", "诚信披露原则：建立透明与信任的学术环境",
  between("对 AI 工具使用情况进行必要披露", "三、动态演进原则"), "基本原则 · 二、诚信披露原则（p.2–3）", notes=PRINCIPLE_NOTE + "附录 Checklist 在可提取文字中为空（可能为图片），未收录。")
P("principle.independent_judgment", "坚持独立判断、避免不加反思的依赖",
  between("学院鼓励师生以积极、开放的态度探索", "\n").strip(), "基本原则 · 三、动态演进原则 第二段（p.2–3）",
  notes=PRINCIPLE_NOTE + "摘自动态演进原则中对师生的行为要求部分，前一段为指南修订机制说明，未收录。")
P("principle.follow_explicit_rules", "遵循已明确规定的使用规范",
  between("需要说明的是，本指南所列各项建议", "\n").strip(), "指南整体结构 · 末段（p.6）",
  notes=PRINCIPLE_NOTE + "课程、导师、会议或期刊另有明确 AI 使用规定时引用本条；项目要求（project.requirements）比指南更严时以项目要求为准。")
P("principle.levels_are_advisory", "使用程度分级为原则性建议",
  between("本指南将 AI 的建议使用程度划分为六个等级", "等级星级标识").strip(), "AI 使用程度分级（p.5）",
  notes=PRINCIPLE_NOTE + "说明 usage_level 字段的含义；一般不需要在具体记录中引用。")

T = "教学篇 · 2. 学生课程学习"
R = "科研篇"
specs = [
 # (rule_id, bullet name, section anchor, source_ref prefix, page, work types, project types, notes)
 ("course.background_knowledge","背景知识了解","2.1 课前准备",T+" · 2.1 课前准备","p.10",["literature_review","other"],["coursework"],""),
 ("course.knowledge_framework","课程知识框架梳理","2.1 课前准备",T+" · 2.1 课前准备","p.10",["other"],["coursework"],""),
 ("course.prereading_summary","课前材料阅读","2.1 课前准备",T+" · 2.1 课前准备","p.10",["literature_review"],["coursework"],""),
 ("course.in_class_explanation","课堂内容辅助理解","2.2 课堂学习",T+" · 2.2 课堂学习","p.10–11",["other"],["coursework"],""),
 ("course.class_notes","课堂笔记整理","2.2 课堂学习",T+" · 2.2 课堂学习","p.10–11",["text_drafting","other"],["coursework"],""),
 ("course.class_recording","课堂记录","2.2 课堂学习",T+" · 2.2 课堂学习","p.10–11",["other"],["coursework"],"与教学篇 1.2 教师侧的「课堂记录」同名，此处为学生侧条款。"),
 ("course.class_discussion","课堂讨论与展示","2.2 课堂学习",T+" · 2.2 课堂学习","p.10–11",["idea_development","text_drafting"],["coursework"],""),
 ("course.in_class_quiz","随堂测验","2.2 课堂学习",T+" · 2.2 课堂学习","p.10–11",["other"],["coursework"],""),
 ("course.text_polishing","文字校验与润色","2.3 课后学习",T+" · 2.3 课后学习","p.11",["text_polishing"],["coursework"],"科研篇 5. 论文写作有对应的 writing.polishing。"),
 ("course.auxiliary_code","辅助性代码编写","2.3 课后学习",T+" · 2.3 课后学习","p.11",["code_assistance","data_analysis"],["coursework"],""),
 ("course.qa","日常答疑","2.3 课后学习",T+" · 2.3 课后学习","p.11–12",["other"],["coursework"],""),
 ("course.knowledge_review","知识点梳理与巩固","2.3 课后学习",T+" · 2.3 课后学习","p.12",["other"],["coursework"],""),
 ("course.exercise_review","习题复习","2.3 课后学习",T+" · 2.3 课后学习","p.12",["other"],["coursework"],""),
 ("course.code_debugging","代码检查与调试","2.3 课后学习",T+" · 2.3 课后学习","p.12",["code_assistance"],["coursework"],""),
 ("course.homework_check","作业检查","2.3 课后学习",T+" · 2.3 课后学习","p.12",["other","code_assistance"],["coursework"],""),
 ("course.solution_hints","解题思路提示","2.3 课后学习",T+" · 2.3 课后学习","p.12",["idea_development","other"],["coursework"],""),
 ("course.ghostwriting_homework","AI 代写作业","2.3 课后学习",T+" · 2.3 课后学习","p.12",["text_drafting","code_assistance","other"],["coursework"],"原文「提交给人 AI」照录。"),
 ("project.literature_search","文献调研","2.4.1 大作业 / 项目",T+" · 2.4.1 大作业 / 项目","p.12–13",["literature_review"],["coursework"],""),
 ("project.feasibility","可行性分析","2.4.1 大作业 / 项目",T+" · 2.4.1 大作业 / 项目","p.12–13",["idea_development"],["coursework"],""),
 ("project.management","项目管理","2.4.1 大作业 / 项目",T+" · 2.4.1 大作业 / 项目","p.12–13",["other"],["coursework"],""),
 ("project.technical_exploration","技术方案探索","2.4.1 大作业 / 项目",T+" · 2.4.1 大作业 / 项目","p.13",["idea_development","code_assistance"],["coursework"],""),
 ("project.report_outline","报告撰写","2.4.1 大作业 / 项目",T+" · 2.4.1 大作业 / 项目","p.13",["text_drafting"],["coursework"],"原文仅涉及报告框架与章节要点建议；让 AI 直接生成报告正文不在此条范围内。"),
 ("project.topic_selection","确定选题","2.4.1 大作业 / 项目",T+" · 2.4.1 大作业 / 项目","p.13",["idea_development"],["coursework"],""),
 ("project.core_implementation","核心内容实现","2.4.1 大作业 / 项目",T+" · 2.4.1 大作业 / 项目","p.13",["code_assistance","idea_development","other"],["coursework"],""),
 ("exam.tests","考试与测验","2.4.2 考试与测验",T+" · 2.4.2 考试与测验","p.14",["other"],["coursework"],""),
 ("exam.independent_assessment","考核","2.4.2 考试与测验",T+" · 2.4.2 考试与测验","p.14",["other","code_assistance"],["coursework"],""),
 ("research.lit_organization","文献整理与记录","# 1. 文献阅读积累",R+" · 1. 文献阅读积累","p.15",["literature_review"],[],""),
 ("research.lit_search","文献检索","# 1. 文献阅读积累",R+" · 1. 文献阅读积累","p.15",["literature_review"],[],""),
 ("research.lit_screening","文献初筛","# 1. 文献阅读积累",R+" · 1. 文献阅读积累","p.15",["literature_review"],[],""),
 ("research.translation","辅助翻译","# 1. 文献阅读积累",R+" · 1. 文献阅读积累","p.15–16",["translation"],[],"原文对象为外文文献的阅读理解；将自己的稿件译成外文不在原文明示范围内。"),
 ("research.concept_explanation","辅助理解","# 1. 文献阅读积累",R+" · 1. 文献阅读积累","p.16",["literature_review","other"],[],""),
 ("research.lit_summary","文献内容总结","# 1. 文献阅读积累",R+" · 1. 文献阅读积累","p.16",["literature_review"],[],""),
 ("research.lit_comparison","文献对比","# 1. 文献阅读积累",R+" · 1. 文献阅读积累","p.16",["literature_review"],[],""),
 ("research.core_reading","核心文献阅读","# 1. 文献阅读积累",R+" · 1. 文献阅读积累","p.16",["literature_review","translation"],[],""),
 ("research.novelty_check","检验创新点","# 2. 构思研究方案",R+" · 2. 构思研究方案","p.17",["idea_development","literature_review"],[],""),
 ("research.limitation_analysis","分析研究局限性","# 2. 构思研究方案",R+" · 2. 构思研究方案","p.17",["idea_development","literature_review"],[],""),
 ("research.plan_refinement","优化研究方案","# 2. 构思研究方案",R+" · 2. 构思研究方案","p.17",["idea_development"],[],""),
 ("research.question_formulation","提出研究问题","# 2. 构思研究方案",R+" · 2. 构思研究方案","p.17",["idea_development"],[],""),
 ("research.plan_design","设计研究方案","# 2. 构思研究方案",R+" · 2. 构思研究方案","p.17–18",["idea_development"],[],""),
 ("research.technical_route","选择技术路线","# 2. 构思研究方案",R+" · 2. 构思研究方案","p.18",["idea_development"],[],""),
 ("research.value_assessment","评估研究价值","# 2. 构思研究方案",R+" · 2. 构思研究方案","p.18",["idea_development"],[],""),
 ("theory.survey","理论调研","# 3. 理论建模",R+" · 3. 理论建模","p.18",["literature_review","idea_development"],[],""),
 ("theory.proof_assist","辅助证明","# 3. 理论建模",R+" · 3. 理论建模","p.18",["idea_development","other"],[],""),
 ("theory.proof_check","证明检查","# 3. 理论建模",R+" · 3. 理论建模","p.18–19",["other"],[],""),
 ("theory.problem_definition","问题定义","# 3. 理论建模",R+" · 3. 理论建模","p.19",["idea_development"],[],""),
 ("theory.core_hypothesis","提出核心假设","# 3. 理论建模",R+" · 3. 理论建模","p.19",["idea_development"],[],""),
 ("theory.autonomous_proof","自主证明","# 3. 理论建模",R+" · 3. 理论建模","p.19",["idea_development","other"],[],""),
 ("theory.misleading_proof","滥用与欺骗","# 3. 理论建模",R+" · 3. 理论建模","p.19",["other"],[],""),
 ("experiment.template_code","自动生成模板化代码","# 4. 实验",R+" · 4. 实验","p.20",["code_assistance","data_analysis"],[],""),
 ("experiment.data_preprocessing","数据预处理","# 4. 实验",R+" · 4. 实验","p.20",["data_analysis","code_assistance"],[],""),
 ("experiment.open_source_docs","开源文档","# 4. 实验",R+" · 4. 实验","p.20",["text_drafting","code_assistance"],[],""),
 ("experiment.design","实验设计","# 4. 实验",R+" · 4. 实验","p.20",["idea_development"],[],""),
 ("experiment.data_analysis","实验数据分析","# 4. 实验",R+" · 4. 实验","p.20–21",["data_analysis"],[],""),
 ("experiment.core_implementation","辅助实验实现","# 4. 实验",R+" · 4. 实验","p.21",["code_assistance"],[],""),
 ("experiment.key_workflow","关键流程设计","# 4. 实验",R+" · 4. 实验","p.21",["idea_development"],[],""),
 ("experiment.data_fabrication","数据造假","# 4. 实验",R+" · 4. 实验","p.21",["data_analysis","other"],[],""),
 ("writing.polishing","润色加工","# 5. 论文写作",R+" · 5. 论文写作","p.21–22",["text_polishing"],[],""),
 ("writing.outline","辅助提纲撰写","# 5. 论文写作",R+" · 5. 论文写作","p.22",["text_drafting","idea_development"],[],""),
 ("writing.synthesis_drafting","归纳分析性内容撰写","# 5. 论文写作",R+" · 5. 论文写作","p.22",["text_drafting","literature_review"],[],""),
 ("writing.method_drafting","原创逻辑写作辅助","# 5. 论文写作",R+" · 5. 论文写作","p.22",["text_drafting"],[],""),
 ("writing.core_content","撰写核心内容","# 5. 论文写作",R+" · 5. 论文写作","p.22",["text_drafting","idea_development"],[],""),
 ("writing.references","撰写参考文献","# 5. 论文写作",R+" · 5. 论文写作","p.22",["text_drafting","literature_review","other"],[],""),
 ("review.reading_aid","辅助阅读","# 6. 审稿",R+" · 6. 审稿","p.23",["literature_review","other"],[],"审稿人身份使用。"),
 ("review.generate_comments","列出审稿问题","# 6. 审稿",R+" · 6. 审稿","p.23",["text_drafting","other"],[],"审稿人身份使用。"),
 ("rebuttal.organize_comments","整理审稿意见","# 7. 回复审稿",R+" · 7. 回复审稿","p.23",["other"],[],""),
 ("rebuttal.core_response","撰写回复核心内容","# 7. 回复审稿",R+" · 7. 回复审稿","p.23",["text_drafting"],[],""),
 ("presentation.slides","生成布局排版","# 8. 成果总结与展示",R+" · 8. 成果总结与展示","p.24",["other"],[],""),
 ("presentation.speech","撰写演讲稿","# 8. 成果总结与展示",R+" · 8. 成果总结与展示","p.24",["text_drafting"],[],""),
 ("presentation.mock_qa","模拟问答","# 8. 成果总结与展示",R+" · 8. 成果总结与展示","p.24",["other"],[],""),
 ("presentation.figures","设计图表","# 8. 成果总结与展示",R+" · 8. 成果总结与展示","p.24",["other","data_analysis"],[],""),
]
PAGE = {}
for rid in ["course.background_knowledge","course.knowledge_framework","course.prereading_summary","course.in_class_explanation","course.class_notes","course.class_recording","course.class_discussion","course.in_class_quiz"]: PAGE[rid]="p.10–11"
for rid in ["course.text_polishing","course.auxiliary_code"]: PAGE[rid]="p.11"
PAGE["course.qa"]="p.11–12"
for rid in ["course.knowledge_review","course.exercise_review","course.code_debugging","course.homework_check","course.solution_hints","course.ghostwriting_homework"]: PAGE[rid]="p.12–13"
for r in specs:
    if r[0].startswith("project."): PAGE[r[0]]="p.13"
    if r[0].startswith("exam."): PAGE[r[0]]="p.14"
    if r[0].startswith("theory."): PAGE[r[0]]="p.18–19"
    if r[0].startswith("experiment."): PAGE[r[0]]="p.20–21"
    if r[0].startswith(("writing.","review.","rebuttal.")): PAGE[r[0]]="p.22–23"
    if r[0].startswith("presentation."): PAGE[r[0]]="p.24"
for rid in ["research.lit_organization","research.lit_search","research.lit_screening"]: PAGE[rid]="p.15"
PAGE["research.translation"]="p.15–16"
for rid in ["research.concept_explanation","research.lit_summary","research.lit_comparison","research.core_reading"]: PAGE[rid]="p.16–17"
for rid in ["research.novelty_check","research.limitation_analysis","research.plan_refinement","research.question_formulation"]: PAGE[rid]="p.17"
PAGE["research.plan_design"]="p.17–18"
for rid in ["research.technical_route","research.value_assessment"]: PAGE[rid]="p.18–19"
PAGE["writing.polishing"]="p.21–22"
for rid, name, anchor, ref, page, wts, pts, notes in specs:
    page = PAGE[rid]
    text, lvl = bullet(name, anchor)
    assert all(w in ALL for w in wts), rid
    rules.append(dict(rule_id=rid, title=name, usage_level=lvl, text=text,
        source_ref=f"{ref} · {lvl}「{name}」（{page}）", applies_to_work_types=wts,
        applies_to_project_types=pts, notes=notes))
ids = [r["rule_id"] for r in rules]
assert len(ids) == len(set(ids))
data = {"rule_set_id": "tsinghua-collegeai-ai-guide", "version": "2026年版",
  "source_title": "清华大学人工智能学院 AI 使用指南（2026 年版）",
  "source_url": "https://collegeai.tsinghua.edu.cn/pdf/GuidelinesforAIUse.pdf",
  "rules": rules}
json.dump(data, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
open(sys.argv[2], "a").write("\n")
print(len(rules))
