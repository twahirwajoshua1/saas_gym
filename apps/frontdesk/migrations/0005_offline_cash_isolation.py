"""Cash taken while offline is visible only inside its gym."""

from django.db import migrations

APPLY = """
ALTER TABLE frontdesk_offlinecash ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON frontdesk_offlinecash FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id());
"""
UNDO = """
DROP POLICY IF EXISTS gym_isolation ON frontdesk_offlinecash;
ALTER TABLE frontdesk_offlinecash DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("frontdesk", "0004_offline_cash")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
