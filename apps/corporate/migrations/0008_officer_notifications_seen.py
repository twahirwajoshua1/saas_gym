"""
When an officer last opened their notification page.

The officer row was readable but not writable: `officer_read` is a SELECT
policy and there was no UPDATE policy, because until now nothing about an
officer was ever changed from the portal. Marking the page seen is such a
change, so this adds the narrowest policy that allows it — an officer may
write their own row, and only their own.

Everything else about an officer (which company, whether they are active)
is still set by the gym's or the platform's side, never from here.
"""

from django.db import migrations, models

APPLY = """
CREATE POLICY officer_marks_own_row ON corporate_companyofficer FOR UPDATE TO gymos_app
    USING (person_id = app_current_person_id())
    WITH CHECK (person_id = app_current_person_id());
"""

UNDO = """
DROP POLICY IF EXISTS officer_marks_own_row ON corporate_companyofficer;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("corporate", "0007_payment_report"),
    ]

    operations = [
        migrations.AddField(
            model_name="companyofficer",
            name="notifications_seen_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunSQL(sql=APPLY, reverse_sql=UNDO),
    ]
