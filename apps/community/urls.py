"""
Every community page is reachable three ways, with the same view:

  m_<name>   a member's card link         /card/<token>/community/...
  e_<name>   an employee's card link      /e/<token>/community/...
  s_<name>   a coach, signed in           /community/...

`urls_table` below lists each page once; the three addresses are made from it.
"""

from django.urls import path

from apps.community import views

app_name = "community"

# (name, address, view)
PAGES = [
    ("home", "", views.home),
    ("welcome", "welcome/", views.welcome),
    ("birth", "birth/", views.birth),
    ("me", "me/", views.me),
    ("me_edit", "me/edit/", views.me_edit),
    ("photo", "photo/<str:username>/", views.photo),
    ("person", "people/<str:username>/", views.person),
    ("find_gym", "find-a-gym/", views.find_gym),
    ("post_new", "posts/new/", views.post_new),
    ("post", "posts/<uuid:public_id>/", views.post),
    ("post_like", "posts/<uuid:public_id>/like/", views.post_like),
    ("post_save", "posts/<uuid:public_id>/save/", views.post_save),
    ("post_delete", "posts/<uuid:public_id>/delete/", views.post_delete),
    ("post_photo", "posts/<uuid:public_id>/photo/", views.post_photo),
    ("follow", "people/<str:username>/follow/", views.follow),
    ("saved", "saved/", views.saved),
    ("challenge_new", "challenges/new/", views.challenge_new),
    ("entry_new", "posts/<uuid:public_id>/enter/", views.entry_new),
    ("post_verify", "posts/<uuid:public_id>/verify/", views.post_verify),
    ("post_unverify", "posts/<uuid:public_id>/unverify/", views.post_unverify),
    ("witness_ask", "posts/<uuid:public_id>/witness/", views.witness_ask),
    ("witness_list", "witness/", views.witness_list),
    ("witness_close", "witness/<int:request_id>/close/", views.witness_close),
    ("post_seen", "posts/<uuid:public_id>/seen/", views.post_seen),
    ("stats", "stats/", views.stats),
    ("notifications", "notifications/", views.notifications),
    ("verify", "me/verified/", views.verify_apply),
    ("crew", "crew/", views.crew),
    ("crew_detail", "crew/<uuid:public_id>/", views.crew_detail),
    ("crew_invite", "crew/<uuid:public_id>/invite/", views.crew_invite),
    ("crew_answer", "crew/<uuid:public_id>/answer/", views.crew_answer),
    ("crew_leave", "crew/<uuid:public_id>/leave/", views.crew_leave),
    ("crew_mute", "crew/<uuid:public_id>/mute/", views.crew_mute),
    ("crew_remove", "crew/<uuid:public_id>/remove/<str:username>/", views.crew_remove),
    ("crew_activity", "crew/<uuid:public_id>/activity/", views.crew_activity),
    ("crew_ask", "people/<str:username>/crew/", views.crew_ask),
    ("meetup_new", "meetups/new/", views.meetup_new),
    ("meetup_join", "posts/<uuid:public_id>/join/", views.meetup_join),
    ("inbox", "messages/", views.inbox),
    ("thread", "messages/<str:username>/", views.thread),
    ("report_new", "report/<str:what>/<str:ref>/", views.report_new),
    ("push_subscribe", "push/subscribe/", views.push_subscribe),
    ("push_unsubscribe", "push/unsubscribe/", views.push_unsubscribe),
    ("install", "install/", views.install),
    ("leaderboards", "leaderboards/", views.leaderboards),
    ("hide_activity", "me/hide-activity/", views.hide_activity),
    ("request_answer", "messages/<str:username>/answer/", views.request_answer),
    ("foods", "foods/", views.foods),
    ("ask_nutritionist", "ask-a-nutritionist/", views.ask_nutritionist),
    ("buddies", "gym-buddies/", views.buddies),
]

PREFIXES = {
    "m": "card/<str:token>/community/",
    "e": "e/<str:token>/community/",
    "s": "community/",
    "x": "x/<str:token>/community/",  # experts the platform team signed up
}


def _routes():
    for kind, prefix in PREFIXES.items():
        for name, address, view in PAGES:
            yield path(prefix + address, view, {"kind": kind}, name=f"{kind}_{name}")


urlpatterns = [path("sw.js", views.service_worker, name="service_worker"), *_routes()]
