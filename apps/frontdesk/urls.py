from django.urls import path

from apps.frontdesk import views, views_coins

app_name = "frontdesk"

urlpatterns = [
    path("gym/desk/", views.desk, name="desk"),
    path("gym/desk/search/", views.desk_search, name="desk_search"),
    path("gym/desk/reach-out/", views.follow_ups, name="follow_ups"),
    path("gym/desk/door-log/", views.door_log, name="door_log"),
    path("gym/desk/offline/", views.offline_desk, name="offline"),
    path("gym/desk/offline/members.json", views.offline_members, name="offline_members"),
    path("gym/desk/offline/sync/", views.offline_sync, name="offline_sync"),
    path("gym/desk/offline/sw.js", views.offline_worker, name="offline_worker"),
    path(
        "gym/desk/offline-cash/<uuid:public_id>/done/",
        views.offline_cash_done,
        name="offline_cash_done",
    ),
    path("gym/members/", views.people, name="people"),
    path("gym/my-shift/", views.my_shift, name="my_shift"),
    path("gym/my-coins/", views_coins.my_coins, name="my_coins"),
    path("gym/rewards/hand-over/", views_coins.reward_hand_over, name="reward_hand_over"),
    path("gym/members/<uuid:public_id>/message/", views_coins.message_tap, name="message_tap"),
    path("gym/door/", views.door, name="door"),
    path("gym/door/massage/", views.door_massage, name="door_massage"),
    path("gym/signups/<uuid:public_id>/pay/", views.signup_accept, name="signup_accept"),
    path("gym/signups/<uuid:public_id>/drop/", views.signup_drop, name="signup_drop"),
    path("gym/desk/problems/<uuid:public_id>/done/", views.problem_done, name="problem_done"),
    path("gym/tablets/", views.tablets, name="tablets"),
    path("gym/tablets/<uuid:public_id>/", views.tablet_action, name="tablet_action"),
    # The entrance tablet (no sign-in)
    path("tablet/", views.kiosk, name="kiosk"),
    path("tablet/code/", views.kiosk_code, name="kiosk_code"),
    path("gym/members/<uuid:public_id>/photo/", views.member_photo, name="member_photo"),
    path("gym/photo-requests/<uuid:public_id>/", views.photo_request, name="photo_request"),
    path("tablet/connect/", views.kiosk_connect, name="kiosk_connect"),
    path("tablet/scan/", views.kiosk_scan, name="kiosk_scan"),
    path("tablet/pin/", views.kiosk_pin, name="kiosk_pin"),
    path("tablet/enter/<uuid:public_id>/", views.kiosk_enter, name="kiosk_enter"),
    path(
        "tablet/member/<uuid:public_id>/",
        views.kiosk_member_enter,
        name="kiosk_member_enter",
    ),
    path("tablet/idle/", views.kiosk_idle, name="kiosk_idle"),
]
