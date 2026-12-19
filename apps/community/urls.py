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
]

PREFIXES = {
    "m": "card/<str:token>/community/",
    "e": "e/<str:token>/community/",
    "s": "community/",
}


def _routes():
    for kind, prefix in PREFIXES.items():
        for name, address, view in PAGES:
            yield path(prefix + address, view, {"kind": kind}, name=f"{kind}_{name}")


urlpatterns = list(_routes())
