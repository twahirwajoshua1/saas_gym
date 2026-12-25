from django.urls import path

from apps.dashboard import views

app_name = "dashboard"

urlpatterns = [
    path("figures/", views.figures, name="figures"),
    path("plan/", views.plan, name="plan"),
    path("renewals/", views.renewals, name="renewals"),
    path("community/", views.community, name="community"),
    path("trials/", views.trials, name="trials"),
    path("growth/", views.growth, name="growth"),
    path("deep/", views.deep_figures, name="deep"),
    path("reports/", views.reports, name="reports"),
    path("reports/download.<str:suffix>", views.report_download, name="report_download"),
]
