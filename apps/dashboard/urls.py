from django.urls import path

from apps.dashboard import views

app_name = "dashboard"

urlpatterns = [
    path("figures/", views.figures, name="figures"),
    path("renewals/", views.renewals, name="renewals"),
    path("reports/", views.reports, name="reports"),
    path("reports/download.<str:suffix>", views.report_download, name="report_download"),
]
