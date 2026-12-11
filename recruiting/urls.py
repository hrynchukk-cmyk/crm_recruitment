from django.urls import path

from . import views

app_name = "recruiting"

urlpatterns = [
    path("", views.vacancy_list, name="vacancy_list"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("workua/sync/", views.workua_sync_all, name="workua_sync_all"),
    path("companies/", views.company_list, name="company_list"),
    path("team/", views.team_list, name="team_list"),
    path("team/new/", views.team_user_form, name="team_user_create"),
    path("team/<int:pk>/", views.team_user_form, name="team_user_edit"),
    path("team/transfer/", views.data_transfer, name="data_transfer"),
    path("team/transfer/export/", views.data_transfer_export, name="data_transfer_export"),
    path("companies/new/", views.company_form, name="company_create"),
    path("companies/<int:pk>/", views.company_form, name="company_edit"),
    path("vacancies/new/", views.vacancy_form, name="vacancy_create"),
    path("vacancies/<int:pk>/", views.vacancy_detail, name="vacancy_detail"),
    path("vacancies/<int:pk>/edit/", views.vacancy_form, name="vacancy_edit"),
    path("vacancies/<int:pk>/sync-workua/", views.vacancy_sync_workua, name="vacancy_sync_workua"),
    path("vacancies/<int:pk>/add-candidate/", views.vacancy_add_candidate, name="vacancy_add_candidate"),
    path("vacancies/<int:pk>/import/", views.vacancy_import, name="vacancy_import"),
    path("vacancies/<int:pk>/board/template/", views.vacancy_board_template, name="vacancy_board_template"),
    path("vacancies/<int:pk>/receipts/", views.vacancy_receipt_upload, name="vacancy_receipt_upload"),
    path("vacancies/<int:pk>/receipts/<int:receipt_pk>/", views.vacancy_receipt_file, name="vacancy_receipt_file"),
    path("vacancies/<int:pk>/receipts/<int:receipt_pk>/delete/", views.vacancy_receipt_delete, name="vacancy_receipt_delete"),
    path("vacancies/<int:pk>/guarantee/", views.vacancy_guarantee, name="vacancy_guarantee"),
    path("vacancies/<int:pk>/reopen/", views.vacancy_reopen, name="vacancy_reopen"),
    path("vacancies/<int:pk>/board/settings/", views.board_settings, name="board_settings"),
    path("stages/new/", views.stage_create, name="stage_create"),
    path("stages/<int:pk>/edit/", views.stage_update, name="stage_update"),
    path("stages/<int:pk>/delete/", views.stage_delete, name="stage_delete"),
    path("boards/<int:pk>/delete/", views.board_template_delete, name="board_template_delete"),
    path("applications/<int:pk>/", views.application_detail, name="application_detail"),
    path("applications/<int:pk>/stage/", views.application_stage, name="application_stage"),
    path("applications/<int:pk>/start/", views.application_start, name="application_start"),
    path("applications/<int:pk>/note/", views.application_note, name="application_note"),
    path("applications/<int:pk>/note-inline/", views.application_note_inline, name="application_note_inline"),
    path("applications/<int:pk>/channel/", views.application_channel, name="application_channel"),
    path("applications/<int:pk>/workua-file/", views.application_workua_file, name="application_workua_file"),
    path("candidates/<int:pk>/edit/", views.candidate_edit, name="candidate_edit"),
]
