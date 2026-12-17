"""
One visit and a day pass are the same thing to the person paying, so a gym
now sets one price for it (the facility's one-visit price) and the price grid
has no Day pass column (decision 0038).

A day pass for a single facility that is still on sale stops being sold here.
It is archived, never deleted: anyone who bought one keeps it until it ends.
Day passes covering several facilities (such as "Daily pass") and trial passes
are not touched.
"""

from django.db import migrations


def archive_single_facility_day_passes(apps, schema_editor):
    Package = apps.get_model("members", "Package")
    for package in Package.objects.filter(
        is_active=True, kind="time", duration_count=1, duration_unit="day", is_trial=False
    ):
        if package.included_services.count() == 1:
            Package.objects.filter(pk=package.pk).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [("members", "0028_friend_discount_invite_photo")]

    operations = [
        migrations.RunPython(archive_single_facility_day_passes, migrations.RunPython.noop)
    ]
