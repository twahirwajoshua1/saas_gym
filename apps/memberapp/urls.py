from django.urls import path

from apps.memberapp import views, views_train

app_name = "memberapp"

urlpatterns = [
    path("card/<str:token>/", views.card, name="card"),
    path("api/v1/card/<str:token>/", views.card_api, name="card_api"),
    path("card/<str:token>/manifest.webmanifest", views.manifest, name="manifest"),
    path("card/<str:token>/progress/", views_train.progress, name="progress"),
    path("card/<str:token>/progress/lift/<str:name>/", views_train.lift_history, name="lift"),
    path("card/<str:token>/book/", views_train.book, name="book"),
    path("card/<str:token>/book/place/<uuid:public_id>/", views_train.place, name="place"),
    path(
        "card/<str:token>/book/place/<uuid:public_id>/cancel/",
        views_train.place_cancel,
        name="place_cancel",
    ),
    path(
        "card/<str:token>/book/massage/<uuid:public_id>/",
        views_train.massage_request,
        name="massage_request",
    ),
    path("card/<str:token>/train/", views_train.train, name="train"),
    path("card/<str:token>/train/start/", views_train.workout_start, name="workout_start"),
    path("card/<str:token>/train/workout/<uuid:public_id>/", views_train.workout, name="workout"),
    path("card/<str:token>/train/activity/", views_train.activity, name="activity"),
    path("card/<str:token>/train/plan/", views_train.plan_edit, name="plan_new"),
    path("card/<str:token>/train/plan/<uuid:public_id>/", views_train.plan_edit, name="plan_edit"),
    path("card/<str:token>/train/reminder.ics", views_train.calendar_reminder, name="reminder"),
    path("card/<str:token>/offers/", views_train.offers, name="offers"),
    path("card/<str:token>/invite/", views.invite, name="invite"),
    path("card/<str:token>/invite-photo/", views.invite_photo, name="invite_photo"),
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
    path("gym/places/", views_train.places_admin, name="places_admin"),
    path("gym/members/<uuid:public_id>/plans/", views_train.member_plans, name="member_plans"),
    path("gym/members-app/", views.settings, name="settings"),
    path("gym/members-app/invite-photo/", views.invite_photo_upload, name="invite_photo_upload"),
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
