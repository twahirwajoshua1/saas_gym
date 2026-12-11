"""Tenant isolation, lock 2, for goals, announcements, messages, payment notices and phone requests."""

from django.db import migrations

TABLES = [
    "members_membergoal",
    "members_announcement",
    "members_supportmessage",
    "members_paymentnotice",
    "members_phonechangerequest",
]

APPLY = "\n".join(
    f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON {table}
    FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id())
    WITH CHECK (gym_id = app_current_gym_id());
"""
    for table in TABLES
)
UNDO = "\n".join(
    f"""
DROP POLICY IF EXISTS gym_isolation ON {table};
ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;
"""
    for table in TABLES
)


class Migration(migrations.Migration):
    dependencies = [("members", "0025_member_app_extras")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
