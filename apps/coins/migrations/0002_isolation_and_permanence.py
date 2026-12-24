"""
Coin entries are permanent: a mistake is put right with a reversing entry,
never by changing or deleting one. Message taps belong to a gym: lock 2.
"""

from django.db import migrations

APPLY = """
CREATE FUNCTION coins_entries_are_permanent() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'Coin entries are permanent; add a reversing entry instead.';
END
$$;
CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON coins_coinentry
    FOR EACH ROW EXECUTE FUNCTION coins_entries_are_permanent();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON coins_coinentry
    FOR EACH STATEMENT EXECUTE FUNCTION coins_entries_are_permanent();
REVOKE UPDATE, DELETE, TRUNCATE ON coins_coinentry FROM gymos_app;

ALTER TABLE coins_messagetap ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON coins_messagetap
    FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id())
    WITH CHECK (gym_id = app_current_gym_id());
"""

UNDO = """
DROP POLICY IF EXISTS gym_isolation ON coins_messagetap;
ALTER TABLE coins_messagetap DISABLE ROW LEVEL SECURITY;
DROP TRIGGER IF EXISTS no_truncate ON coins_coinentry;
DROP TRIGGER IF EXISTS no_change ON coins_coinentry;
DROP FUNCTION IF EXISTS coins_entries_are_permanent();
GRANT UPDATE, DELETE, TRUNCATE ON coins_coinentry TO gymos_app;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_database_role"),
        ("coins", "0001_initial"),
    ]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
