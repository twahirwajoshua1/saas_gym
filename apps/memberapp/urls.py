from django.urls import path

from apps.memberapp import views

app_name = "memberapp"

urlpatterns = [
    path("card/<str:token>/", views.card, name="card"),
    path("api/v1/card/<str:token>/", views.card_api, name="card_api"),
    path("card/<str:token>/manifest.webmanifest", views.manifest, name="manifest"),
    path("card/<str:token>/progress/", views.progress, name="progress"),
    path("card/<str:token>/invite/", views.invite, name="invite"),
    path("card/<str:token>/journey/", views.journey, name="journey"),
    path("card/<str:token>/profile/", views.profile, name="profile"),
    path("card/<str:token>/payments/", views.payments, name="payments"),
    path("card/<str:token>/sessions/", views.sessions, name="sessions"),
    path("card/<str:token>/notices/", views.notices, name="notices"),
    path("card/<str:token>/paid/", views.payment_notice, name="payment_notice"),
    path("card/<str:token>/receipts/<uuid:public_id>/", views.receipt, name="receipt"),
    path("card/<str:token>/forget/", views.forget_phone, name="forget_phone"),
    path("card/<str:token>/photo/", views.photo, name="photo"),
    path("card/<str:token>/check-in/", views.check_in, name="check_in"),
    path("card/<str:token>/renew/", views.card_renew, name="card_renew"),
    path(
        "card/<str:token>/renew/<uuid:public_id>/",
        views.card_renew_confirm,
        name="card_renew_confirm",
    ),
    path("card/<str:token>/classes/", views.card_classes, name="card_classes"),
    path("card/<str:token>/classes/<uuid:public_id>/", views.card_book, name="card_book"),
    path(
        "card/<str:token>/classes/<uuid:public_id>/review/", views.card_review, name="card_review"
    ),
    path("card/<str:token>/trainers/", views.card_trainers, name="card_trainers"),
    path(
        "card/<str:token>/trainers/<uuid:public_id>/book/",
        views.card_book_trainer,
        name="card_book_trainer",
    ),
    path(
        "card/<str:token>/trainers/<uuid:public_id>/cancel/",
        views.card_cancel_trainer,
        name="card_cancel_trainer",
    ),
    path("gym/members-app/", views.settings, name="settings"),
    path("gym/members-app/new-code/", views.new_print_code, name="new_print_code"),
    path("gym/members-app/wall-card/<uuid:branch_id>/", views.wall_card, name="wall_card"),
    path("gym/members/<uuid:public_id>/photo/upload/", views.photo_upload, name="photo_upload"),
    path("gym/requests/<str:kind>/<uuid:public_id>/", views.request_done, name="request_done"),
    path("gym/members-app/announce/", views.announce, name="announce"),
    path(
        "gym/members-app/announce/<int:announcement_id>/remove/",
        views.unannounce,
        name="unannounce",
    ),
    path("in/<uuid:branch_id>/<str:code>/", views.scan, name="scan"),
    path("gym/members/<uuid:public_id>/card/", views.card_panel, name="card_panel"),
    path("gym/members/<uuid:public_id>/card/link/", views.card_link, name="card_link"),
]
