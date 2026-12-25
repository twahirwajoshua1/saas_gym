"""
The address book of the application: which web address leads to which code.

Each module keeps its own list of addresses in its own `urls.py`,
and this file simply includes them.
"""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("i18n/", include("django.conf.urls.i18n")),
    path("platform/", include("apps.platformadmin.urls")),
    path("accounts/", include("apps.accounts.urls")),
    path("gym/modules/", include("apps.modules.urls")),
    path("", include("apps.mobilemoney.urls")),
    path("", include("apps.sales.urls")),
    path("", include("apps.shop.urls")),
    path("", include("apps.api.urls")),
    path("", include("apps.memberapp.urls")),
    path("", include("apps.community.urls")),
    path("", include("apps.corporate.urls")),
    path("", include("apps.frontdesk.urls")),
    path("gym/spreadsheets/", include("apps.spreadsheets.urls")),
    path("gym/staff/", include("apps.team.urls")),
    path("gym/", include("apps.dashboard.urls")),
    path("gym/", include("apps.classes.urls")),
    path("gym/", include("apps.attendance.urls")),
    path("gym/", include("apps.billing.urls")),
    path("gym/", include("apps.massage.urls")),
    path("gym/", include("apps.members.urls")),
    path("gym/", include("apps.gyms.urls")),
    path("", include("apps.core.urls")),
]
