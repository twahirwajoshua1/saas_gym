"""Tenant isolation, lock 2, for the deals partners give the gym's members."""

from django.db import migrations

APPLY = """
ALTER TABLE members_memberdeal ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON members_memberdeal
    FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id())
    WITH CHECK (gym_id = app_current_gym_id());
"""

UNDO = """
DROP POLICY IF EXISTS gym_isolation ON members_memberdeal;
ALTER TABLE members_memberdeal DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("members", "0036_member_deals")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
