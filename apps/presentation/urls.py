from django.urls import path

from . import api, eval_pages, import_pages, pages, rule_pages

urlpatterns = [
    # JSON interface (PLAN.md「本地接口草案」plus helpers for the adapter and demos).
    path("projects", api.projects, name="api-projects"),
    path("projects/<uuid:project_id>", api.project_detail, name="api-project"),
    path("projects/<uuid:project_id>/analysis-prompt", api.analysis_prompt, name="api-analysis-prompt"),
    path("projects/<uuid:project_id>/records", api.project_records, name="api-project-records"),
    path("projects/<uuid:project_id>/export", api.project_export, name="api-project-export"),
    path("drafts", api.drafts, name="api-drafts"),
    path("drafts/analyze", api.drafts_analyze, name="api-drafts-analyze"),
    path("drafts/<uuid:operation_id>", api.draft_detail, name="api-draft"),
    path("records/confirm", api.records_confirm, name="api-records-confirm"),
    path("records/manual", api.records_manual, name="api-records-manual"),
    path("records/<uuid:record_id>", api.record_detail, name="api-record"),
    path("records/<uuid:record_id>/review-items", api.review_items, name="api-review-items"),
    path("records/<uuid:record_id>/review-items/<uuid:item_id>", api.review_item_detail,
         name="api-review-item"),
    # HTML pages.
    path("ui/script", pages.switch_script, name="ui-script"),
    path("", pages.home, name="ui-home"),
    path("ui/", pages.home, name="ui-home-alias"),
    path("ui/projects/", pages.projects_page, name="ui-projects"),
    path("ui/rules/", rule_pages.catalogue, name="ui-rules"),
    path("ui/projects/<uuid:project_id>/", pages.project_page, name="ui-project"),
    path("ui/projects/<uuid:project_id>/analyze/", pages.analyze_page, name="ui-analyze"),
    path("ui/projects/<uuid:project_id>/import/", import_pages.upload, name="ui-import-upload"),
    path("ui/projects/<uuid:project_id>/imports/<uuid:batch_id>/", import_pages.detail, name="ui-import"),
    path("ui/projects/<uuid:project_id>/imports/<uuid:batch_id>/status", import_pages.status, name="ui-import-status"),
    path("ui/projects/<uuid:project_id>/manual/", pages.manual_page, name="ui-manual"),
    path("ui/projects/<uuid:project_id>/export/", pages.export_page, name="ui-export"),
    path("ui/drafts/<uuid:operation_id>/", pages.draft_page, name="ui-draft"),
    path("ui/records/<uuid:record_id>/", pages.record_page, name="ui-record"),
    # Evaluation panel (reports/ and tests/cases/, read-only).
    path("ui/evals/", eval_pages.evals_page, name="ui-evals"),
    path("ui/evals/run/", eval_pages.run_page, name="ui-eval-progress"),
    path("ui/evals/run/status", eval_pages.run_status, name="ui-eval-status"),
    path("ui/evals/cases/", eval_pages.cases_page, name="ui-eval-cases"),  # old list -> home
    path("ui/evals/cases/<str:case_id>/", eval_pages.case_page, name="ui-eval-case"),
    path("ui/evals/reports/<str:name>/", eval_pages.report_page, name="ui-eval-report"),
    path("ui/evals/reports/<str:name>/<str:case_id>/<int:run>/", eval_pages.result_page,
         name="ui-eval-run-old"),  # old run URL -> runs/
    path("ui/evals/runs/<str:name>/<str:case_id>/<int:run>/", eval_pages.trace_page,
         name="ui-eval-run"),
]
