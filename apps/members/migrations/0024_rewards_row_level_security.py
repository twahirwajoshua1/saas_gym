"""Tenant isolation, lock 2, for earned rewards."""

from django.db import migrations

APPLY = """
ALTER TABLE members_reward ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON members_reward
    FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id())
    WITH CHECK (gym_id = app_current_gym_id());
"""
UNDO = """
DROP POLICY IF EXISTS gym_isolation ON members_reward;
ALTER TABLE members_reward DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("members", "0023_referrals_and_rewards")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
