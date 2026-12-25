from django.urls import path

from apps.sales import views

app_name = "sales"

urlpatterns = [
    path("gym/asked/", views.lead_list, name="leads"),
    path("gym/asked/add/", views.lead_add, name="lead_add"),
    path("gym/asked/<uuid:public_id>/reach/", views.reach, name="reach"),
    path("gym/asked/<uuid:public_id>/status/", views.status, name="status"),
    path("gym/asked/<uuid:public_id>/note/", views.note, name="note"),
]
