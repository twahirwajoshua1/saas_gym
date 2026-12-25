from django.urls import path

from apps.memberapp import views, views_coins, views_join, views_site, views_train

app_name = "memberapp"

# Pages only members use. Somebody who has not paid, or whose package ended,
# sees a Renew page instead; history, payments and renewing stay open.
members_only = views.for_active_members

urlpatterns = [
    path("g/<slug:slug>/", views_site.site, name="site"),
    path("g/<slug:slug>/visit/", views_site.book_visit, name="book_visit"),
    path(
        "gym/join/<uuid:gym_id>/massage/<uuid:type_id>/",
        views_join.join_massage,
        name="join_massage",
    ),
    path(
        "gym/join/<uuid:gym_id>/class/<uuid:service_id>/", views_join.join_class, name="join_class"
    ),
    path("card/find/", views.find_card, name="find_card"),
    path("email/confirm/<str:code>/", views.email_confirm, name="email_confirm"),
    path("card/<str:token>/", views.card, name="card"),
    path("api/v1/card/<str:token>/", views.card_api, name="card_api"),
    path("card/<str:token>/manifest.webmanifest", views.manifest, name="manifest"),
    path("card/<str:token>/progress/", views_train.progress, name="progress"),
    path("card/<str:token>/progress/lift/<str:name>/", views_train.lift_history, name="lift"),
    path("card/<str:token>/book/", members_only(views_train.book), name="book"),
    path(
        "card/<str:token>/book/place/<uuid:public_id>/",
        members_only(views_train.place),
        name="place",
    ),
    path(
        "card/<str:token>/book/place/<uuid:public_id>/cancel/",
        views_train.place_cancel,
        name="place_cancel",
    ),
    path(
        "card/<str:token>/book/massage/<uuid:public_id>/",
        members_only(views_train.massage_request),
        name="massage_request",
    ),
    path("card/<str:token>/train/", members_only(views_train.train), name="train"),
    path(
        "card/<str:token>/train/start/",
        members_only(views_train.workout_start),
        name="workout_start",
    ),
    path(
        "card/<str:token>/train/workout/<uuid:public_id>/",
        members_only(views_train.workout),
        name="workout",
    ),
    path("card/<str:token>/train/activity/", members_only(views_train.activity), name="activity"),
    path("card/<str:token>/train/plan/", members_only(views_train.plan_edit), name="plan_new"),
    path("card/<str:token>/train/exercises/", views_train.exercises, name="exercises"),
    path(
        "exercises/<uuid:public_id>/picture/",
        views_train.exercise_picture,
        name="exercise_picture",
    ),
    path(
        "exercise/<uuid:public_id>/video.mp4",
        views_train.exercise_video,
        name="exercise_video",
    ),
    path(
        "card/<str:token>/train/plan/<uuid:public_id>/",
        members_only(views_train.plan_edit),
        name="plan_edit",
    ),
    path("card/<str:token>/train/reminder.ics", views_train.calendar_reminder, name="reminder"),
    path("card/<str:token>/offers/", views_train.offers, name="offers"),
    path("card/<str:token>/coins/", views_coins.coins_page, name="coins"),
    path("card/<str:token>/invite/", members_only(views.invite), name="invite"),
    path("card/<str:token>/invite-photo/", views.invite_photo, name="invite_photo"),
    path("card/<str:token>/journey/", views.journey, name="journey"),
    path("card/<str:token>/profile/", views.profile, name="profile"),
    path("card/<str:token>/payments/", views.payments, name="payments"),
    path("card/<str:token>/sessions/", views.sessions, name="sessions"),
    path("card/<str:token>/notices/", views.notices, name="notices"),
    path("card/<str:token>/paid/", views.payment_notice, name="payment_notice"),
    path("card/<str:token>/pay-now/", views.pay_now, name="pay_now"),
    path("card/<str:token>/pay-now/status/", views.pay_status, name="pay_status"),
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
    path("card/<str:token>/classes/", members_only(views.card_classes), name="card_classes"),
    path("card/<str:token>/age/", views.age_reminder, name="age_reminder"),
    path(
        "card/<str:token>/classes/<uuid:public_id>/",
        members_only(views.card_book),
        name="card_book",
    ),
    path(
        "card/<str:token>/classes/<uuid:public_id>/review/", views.card_review, name="card_review"
    ),
    path("card/<str:token>/trainers/", members_only(views.card_trainers), name="card_trainers"),
    path(
        "card/<str:token>/trainers/<uuid:public_id>/book/",
        members_only(views.card_book_trainer),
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
    path("gym/members-app/brand/colour/", views.brand_colour_save, name="brand_colour_save"),
    path("gym/members-app/brand/logo/", views.brand_logo_save, name="brand_logo_save"),
    path("gym/members-app/brand/photos/add/", views.gym_photo_add, name="gym_photo_add"),
    path(
        "gym/members-app/brand/photos/<uuid:public_id>/remove/",
        views.gym_photo_remove,
        name="gym_photo_remove",
    ),
    path("gym/members-app/deals/add/", views.deal_add, name="deal_add"),
    path("gym/members-app/deals/<uuid:public_id>/stop/", views.deal_stop, name="deal_stop"),
    path(
        "gym/members-app/platform-deals/<uuid:public_id>/",
        views.platform_deal_answer,
        name="platform_deal_answer",
    ),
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
