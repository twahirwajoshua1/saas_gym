"""EBM numbers: visible only inside their gym, and permanent."""

from django.db import migrations

APPLY = """
ALTER TABLE billing_ebmnumber ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON billing_ebmnumber FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id());
CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON billing_ebmnumber
    FOR EACH ROW EXECUTE FUNCTION billing_records_are_permanent();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON billing_ebmnumber
    FOR EACH STATEMENT EXECUTE FUNCTION billing_records_are_permanent();
REVOKE UPDATE, DELETE, TRUNCATE ON billing_ebmnumber FROM gymos_app;
"""

UNDO = """
GRANT UPDATE, DELETE ON billing_ebmnumber TO gymos_app;
DROP TRIGGER IF EXISTS no_truncate ON billing_ebmnumber;
DROP TRIGGER IF EXISTS no_change ON billing_ebmnumber;
DROP POLICY IF EXISTS gym_isolation ON billing_ebmnumber;
ALTER TABLE billing_ebmnumber DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("billing", "0011_ebm_number")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
