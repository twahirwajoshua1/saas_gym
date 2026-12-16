from django.urls import path
from django.views.generic import RedirectView

from apps.core import views

app_name = "core"

urlpatterns = [
    # The front door is the sign-in page; a person already signed in goes on from there.
    path(
        "", RedirectView.as_view(pattern_name="accounts:login", permanent=False), name="front_door"
    ),
    # For us: shows that the application and the database are working.
    path("health/", views.health, name="health"),
]
