from django.urls import path

from apps.mobilemoney import views

app_name = "mobilemoney"

urlpatterns = [
    path("gym/mobile-money/", views.settings_page, name="settings"),
    path("gym/mobile-money/<str:provider>/", views.save, name="save"),
    path("gym/mobile-money/<str:provider>/switch/", views.switch, name="switch"),
    path(
        "pay/callback/<uuid:gym_id>/<uuid:request_id>/",
        views.callback,
        name="callback",
    ),
]
