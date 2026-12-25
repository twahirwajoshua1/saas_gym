from django.urls import path

from apps.corporate import card, portal, views

app_name = "corporate"

urlpatterns = [
    path("start/", views.start, name="start"),
    # The employee's own card (no sign-in)
    path("e/<str:token>/", card.card, name="card"),
    path("e/<str:token>/confirm/<uuid:public_id>/", card.confirm, name="card_confirm"),
    # Gym screens
    path("gym/companies/", views.gym_home, name="gym_home"),
    path("gym/companies/own/new/", views.paper_new, name="paper_new"),
    path("gym/companies/own/<uuid:public_id>/", views.paper_company, name="paper_company"),
    path("gym/companies/own/<uuid:public_id>/add/", views.paper_add, name="paper_add"),
    path(
        "gym/companies/own/<uuid:public_id>/confirm/<uuid:employee_id>/",
        views.paper_confirm,
        name="paper_confirm",
    ),
    path(
        "gym/companies/own/<uuid:public_id>/new-phone/<uuid:employee_id>/",
        views.paper_new_phone,
        name="paper_new_phone",
    ),
    path("join/company/<str:token>/", views.join, name="join"),
    path("gym/companies/contracts/new/", views.contract_new, name="contract_new"),
    path(
        "gym/companies/contracts/<uuid:public_id>/", views.contract_detail, name="contract_detail"
    ),
    path(
        "gym/companies/contracts/<uuid:public_id>/prices/",
        views.contract_prices,
        name="contract_prices",
    ),
    path("gym/companies/contracts/<uuid:public_id>/bill/", views.bill_issue, name="bill_issue"),
    path(
        "gym/companies/contracts/<uuid:public_id>/bill-check/",
        views.bill_check,
        name="bill_check",
    ),
    path("gym/companies/desk/", views.desk, name="desk"),
    path("gym/companies/desk/<uuid:public_id>/", views.desk_check_in, name="desk_check_in"),
    path("gym/companies/visits/", views.visit_list, name="visit_list"),
    path("gym/visits/<uuid:public_id>/change/", views.visit_change, name="visit_change"),
    # The bill a gym sends one company. The gym's own report, which every gym
    # has, is "gym/reports/" in the dashboard application.
    path("gym/companies/reports/", views.reports, name="reports"),
    path(
        "gym/companies/reports/download.<str:suffix>",
        views.report_download,
        name="report_download",
    ),
    path(
        "gym/companies/activities/<uuid:public_id>/cancel/",
        views.activity_cancel,
        name="activity_cancel",
    ),
    path("gym/companies/warnings/", views.warning_list, name="warning_list"),
    path(
        "gym/companies/warnings/<uuid:public_id>/settle/",
        views.warning_settle,
        name="warning_settle",
    ),
    path("gym/companies/bills/", views.bill_list, name="bill_list"),
    path("gym/companies/bills/<uuid:public_id>/", views.bill_detail, name="bill_detail"),
    path("gym/companies/bills/<uuid:public_id>/pay/", views.bill_payment, name="bill_payment"),
    path(
        "gym/companies/reports/<uuid:public_id>/confirm/",
        views.report_confirm,
        name="report_confirm",
    ),
    path(
        "gym/companies/reports/<uuid:public_id>/reject/",
        views.report_reject,
        name="report_reject",
    ),
    path(
        "gym/companies/payments/<uuid:public_id>/reverse/",
        views.bill_payment_reverse,
        name="bill_payment_reverse",
    ),
    path("gym/companies/lines/<int:pk>/credit/", views.bill_line_credit, name="bill_line_credit"),
    # Company screens
    path("company/", portal.portal_home, name="portal_home"),
    path("company/employees/", portal.employee_list, name="employee_list"),
    path("company/employees/add/", portal.employee_add, name="employee_add"),
    path("company/employees/import/", portal.employee_import, name="employee_import"),
    path(
        "company/employees/import/review/",
        portal.employee_import_review,
        name="employee_import_review",
    ),
    path("company/employees/<uuid:public_id>/", portal.employee_detail, name="employee_detail"),
    path(
        "company/employees/<uuid:public_id>/action/",
        portal.employee_action,
        name="employee_action",
    ),
    path("company/contracts/", portal.contract_list, name="portal_contracts"),
    path(
        "company/contracts/<uuid:public_id>/",
        portal.contract_detail,
        name="portal_contract_detail",
    ),
    path(
        "company/contracts/<uuid:public_id>/decide/",
        portal.contract_decide,
        name="portal_contract_decide",
    ),
    path(
        "company/contracts/<uuid:public_id>/end/",
        portal.contract_ask_end,
        name="portal_contract_end",
    ),
    path("company/contracts/open/", portal.contract_open, name="portal_contract_open"),
    path("company/visits/", portal.visit_list, name="portal_visits"),
    path(
        "company/visits/<uuid:public_id>/question/",
        portal.visit_question,
        name="portal_visit_question",
    ),
    path("company/warnings/", portal.warning_list, name="portal_warnings"),
    path("company/talks/", portal.talks, name="portal_talks"),
    path(
        "company/warnings/<uuid:public_id>/accept/",
        portal.warning_accept,
        name="portal_warning_accept",
    ),
    path("company/today/", portal.today, name="portal_today"),
    path("company/notifications/", portal.notifications, name="portal_notifications"),
    path("company/users/", portal.users, name="portal_users"),
    path("company/users/add/", portal.user_add, name="portal_user_add"),
    path("company/users/<int:pk>/", portal.user_action, name="portal_user_action"),
    path("company/bills/", portal.bill_list, name="portal_bills"),
    path(
        "company/bills/<uuid:public_id>/report-payment/",
        portal.bill_report_payment,
        name="portal_bill_report_payment",
    ),
    path("company/league/", portal.league, name="portal_league"),
    path("company/bills/<uuid:public_id>/", portal.bill_detail, name="portal_bill_detail"),
    path("company/bills/<uuid:public_id>/verify/", portal.bill_verify, name="portal_bill_verify"),
]
