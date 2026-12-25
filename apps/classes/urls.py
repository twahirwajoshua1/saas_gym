from django.urls import path

from apps.classes import views

app_name = "classes"

urlpatterns = [
    # A coach's own three screens. No id in the URL: a coach reaches their
    # own work and nobody else's.
    path("coach/", views.my_day, name="my_day"),
    path("coach/online-link/", views.my_online_link, name="my_online_link"),
    path("coach/people/", views.my_people, name="my_people"),
    path("coach/numbers/", views.my_numbers, name="my_numbers"),
    path("classes/", views.timetable, name="timetable"),
    path("classes/schedule/", views.schedule, name="schedule"),
    path("classes/session/<uuid:public_id>/", views.session_detail, name="session_detail"),
    path("classes/session/<uuid:public_id>/edit/", views.session_edit, name="session_edit"),
    path("classes/session/<uuid:public_id>/helpers/", views.session_helper, name="session_helper"),
    path("classes/session/<uuid:public_id>/cancel/", views.session_cancel, name="session_cancel"),
    path("classes/session/<uuid:public_id>/came/", views.mark_came, name="mark_came"),
    path("classes/session/<uuid:public_id>/door/", views.add_at_door, name="add_at_door"),
    path("classes/kinds/", views.class_types, name="class_types"),
    path("classes/kinds/new/", views.class_type_edit, name="class_type_new"),
    path("classes/kinds/<uuid:public_id>/", views.class_type_edit, name="class_type_edit"),
    path(
        "classes/kinds/<uuid:public_id>/archive/",
        views.class_type_archive,
        name="class_type_archive",
    ),
    path("trainers/", views.trainers, name="trainers"),
    path("trainers/<uuid:public_id>/", views.trainer_detail, name="trainer_detail"),
    path("trainers/<uuid:public_id>/edit/", views.trainer_edit, name="trainer_edit"),
    path("trainers/<uuid:public_id>/hours/", views.trainer_hours, name="trainer_hours"),
    path("trainers/new/<uuid:staff_id>/", views.trainer_edit, name="trainer_new"),
    path("trainers/add/", views.trainer_add, name="trainer_add"),
    path("reviews/<uuid:public_id>/hide/", views.review_hide, name="review_hide"),
]
