"""Lock 2 for each gym's answers to platform deals."""

from django.db import migrations

APPLY = """
ALTER TABLE members_platformdealchoice ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON members_platformdealchoice
    FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id())
    WITH CHECK (gym_id = app_current_gym_id());
"""

UNDO = """
DROP POLICY IF EXISTS gym_isolation ON members_platformdealchoice;
ALTER TABLE members_platformdealchoice DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0001_database_role"), ("members", "0043_platform_deals")]
    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
