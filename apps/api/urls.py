from django.urls import path

from apps.api import views

app_name = "api"

urlpatterns = [
    path("gym/connections/", views.keys_page, name="keys"),
    path("gym/connections/<int:pk>/stop/", views.stop, name="stop"),
    path("api/v1/members/", views.members, name="members"),
    path("api/v1/memberships/", views.memberships, name="memberships"),
    path("api/v1/payments/", views.payments, name="payments"),
    path("api/v1/check-ins/", views.check_ins, name="check_ins"),
]
