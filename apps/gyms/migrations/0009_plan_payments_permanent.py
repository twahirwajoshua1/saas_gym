"""Plan payments: visible only inside their gym, and permanent."""

from django.db import migrations

TABLES = ["gyms_planpayment", "gyms_planpaymentreversal"]

APPLY = """
CREATE OR REPLACE FUNCTION plan_records_are_permanent() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'Plan payments are permanent and cannot be changed or deleted (table %).',
        TG_TABLE_NAME;
END
$$;
"""
UNDO = ""
for table in TABLES:
    APPLY += f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON {table} FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id());
CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION plan_records_are_permanent();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON {table}
    FOR EACH STATEMENT EXECUTE FUNCTION plan_records_are_permanent();
REVOKE UPDATE, DELETE, TRUNCATE ON {table} FROM gymos_app;
"""
    UNDO += f"""
GRANT UPDATE, DELETE ON {table} TO gymos_app;
DROP TRIGGER IF EXISTS no_truncate ON {table};
DROP TRIGGER IF EXISTS no_change ON {table};
DROP POLICY IF EXISTS gym_isolation ON {table};
ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;
"""
UNDO += "DROP FUNCTION IF EXISTS plan_records_are_permanent();"


class Migration(migrations.Migration):
    dependencies = [("gyms", "0008_plans")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
