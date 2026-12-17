"""
How members check in by themselves becomes two switches instead of one choice
(decision 0039). Reception scanning a member always works and is not a switch.

Before, a gym picked one way: printed card, door tablet, or desk only. Picking
one was never a decision against the other, so a gym that had the card or the
tablet now gets both. A gym that chose desk only keeps it: both switches off.
"""

from django.db import migrations, models


def carry_over(apps, schema_editor):
    PortalSettings = apps.get_model("members", "PortalSettings")
    PortalSettings.objects.filter(self_check_in="off").update(
        card_scan_on=False, tablet_scan_on=False
    )


class Migration(migrations.Migration):
    dependencies = [("members", "0029_no_single_facility_day_pass")]

    operations = [
        migrations.AddField(
            model_name="portalsettings",
            name="card_scan_on",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="portalsettings",
            name="tablet_scan_on",
            field=models.BooleanField(default=True),
        ),
        migrations.RunPython(carry_over, migrations.RunPython.noop),
        migrations.RemoveField(model_name="portalsettings", name="self_check_in"),
    ]
