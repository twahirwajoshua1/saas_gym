"""
Keeps the sign-in log permanent for 12 months.

The database refuses to change an entry, to empty the table, or to delete an
entry younger than 12 months, for every user including the one that runs
migrations. Older entries may be deleted: that is the yearly clean-up
(`prune_sign_in_log`). The restricted web role may add and read entries, and
nothing else.
"""

from django.db import migrations

APPLY = """
CREATE FUNCTION signin_events_are_kept() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'DELETE' AND OLD.created_at < now() - interval '12 months' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'Sign-in log entries cannot be changed, and are kept for 12 months.';
END
$$;

CREATE TRIGGER signin_events_no_change
    BEFORE UPDATE OR DELETE ON accounts_signinevent
    FOR EACH ROW EXECUTE FUNCTION signin_events_are_kept();

CREATE TRIGGER signin_events_no_truncate
    BEFORE TRUNCATE ON accounts_signinevent
    FOR EACH STATEMENT EXECUTE FUNCTION signin_events_are_kept();

REVOKE UPDATE, DELETE, TRUNCATE ON accounts_signinevent FROM gymos_app;
"""

UNDO = """
GRANT UPDATE, DELETE ON accounts_signinevent TO gymos_app;
DROP TRIGGER IF EXISTS signin_events_no_truncate ON accounts_signinevent;
DROP TRIGGER IF EXISTS signin_events_no_change ON accounts_signinevent;
DROP FUNCTION IF EXISTS signin_events_are_kept();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_database_role"),
        ("accounts", "0005_signinevent"),
    ]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
