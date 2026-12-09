from django.urls import path

from apps.platformadmin import views

app_name = "platformadmin"

urlpatterns = [
    path("", views.gym_list, name="gym_list"),
    path("gyms/add/", views.gym_create, name="gym_create"),
    path("gyms/<uuid:public_id>/", views.gym_detail, name="gym_detail"),
    path("gyms/<uuid:public_id>/module/", views.gym_module, name="gym_module"),
    path("gyms/<uuid:public_id>/active/", views.gym_active, name="gym_active"),
    path("accounts/", views.account_list, name="account_list"),
    path(
        "accounts/<int:user_id>/password/",
        views.account_reset_password,
        name="account_reset_password",
    ),
    path("accounts/<int:user_id>/details/", views.account_update, name="account_update"),
    path("sign-ins/", views.sign_in_log, name="sign_in_log"),
    path("sign-ins/unlock/", views.sign_in_unlock, name="sign_in_unlock"),
    path("companies/", views.company_list, name="company_list"),
    path("companies/add/", views.company_create, name="company_create"),
]
