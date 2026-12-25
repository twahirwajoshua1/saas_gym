"""Leads are visible only inside their gym (tenant isolation, lock 2)."""

from django.db import migrations

TABLES = ["sales_lead", "sales_leadnote"]
APPLY = "".join(
    f"""
ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON {t} FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id());
"""
    for t in TABLES
)
UNDO = "".join(
    f"DROP POLICY IF EXISTS gym_isolation ON {t}; ALTER TABLE {t} DISABLE ROW LEVEL SECURITY;"
    for t in TABLES
)


class Migration(migrations.Migration):
    dependencies = [("sales", "0001_initial")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
