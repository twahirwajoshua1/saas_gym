from django.urls import path

from apps.platformadmin import views

app_name = "platformadmin"

urlpatterns = [
    path("", views.gym_list, name="gym_list"),
    path("gyms/add/", views.gym_create, name="gym_create"),
    path("gyms/<uuid:public_id>/", views.gym_detail, name="gym_detail"),
    path("gyms/<uuid:public_id>/module/", views.gym_module, name="gym_module"),
    path("gyms/<uuid:public_id>/active/", views.gym_active, name="gym_active"),
    path("gyms/<uuid:public_id>/plan/", views.gym_plan, name="gym_plan"),
    path("accounts/", views.account_list, name="account_list"),
    path("accounts/<int:user_id>/", views.account_detail, name="account_detail"),
    path(
        "accounts/<int:user_id>/password/",
        views.account_reset_password,
        name="account_reset_password",
    ),
    path("accounts/<int:user_id>/details/", views.account_update, name="account_update"),
    path("reports/", views.report_list, name="report_list"),
    path("reports/<int:report_id>/", views.report_detail, name="report_detail"),
    path("reports/<int:report_id>/act/", views.report_act, name="report_act"),
    path("experts/", views.expert_list, name="expert_list"),
    path("experts/<int:credential_id>/", views.expert_detail, name="expert_detail"),
    path("experts/<int:credential_id>/proof/", views.expert_proof, name="expert_proof"),
    path("experts/<int:credential_id>/act/", views.expert_act, name="expert_act"),
    path("report-emails/", views.alert_emails, name="alert_emails"),
    path("nightly/", views.nightly, name="nightly"),
    path("sign-ins/", views.sign_in_log, name="sign_in_log"),
    path("sign-ins/unlock/", views.sign_in_unlock, name="sign_in_unlock"),
    path("companies/", views.company_list, name="company_list"),
    path("contracts/", views.contract_list, name="contract_list"),
    path("rewards/", views.rewards, name="rewards"),
    path("deals/", views.deals, name="deals"),
    path("exercises/", views.exercises, name="exercises"),
    path("experts/sign-up/", views.expert_signups, name="experts"),
    path("contracts/<uuid:public_id>/", views.contract_action, name="contract_action"),
    path(
        "companies/requests/<uuid:public_id>/done/",
        views.company_request_close,
        name="company_request_close",
    ),
    path(
        "companies/<uuid:public_id>/logins/<int:officer_id>/admin/",
        views.company_officer_admin,
        name="company_officer_admin",
    ),
    path("companies/add/", views.company_create, name="company_create"),
    path("companies/<uuid:public_id>/", views.company_detail, name="company_detail"),
    path("companies/<uuid:public_id>/edit/", views.company_update, name="company_update"),
    path("companies/<uuid:public_id>/active/", views.company_active, name="company_active"),
    path(
        "companies/<uuid:public_id>/officers/add/",
        views.company_officer_add,
        name="company_officer_add",
    ),
    path(
        "companies/<uuid:public_id>/officers/<int:officer_id>/remove/",
        views.company_officer_remove,
        name="company_officer_remove",
    ),
]
