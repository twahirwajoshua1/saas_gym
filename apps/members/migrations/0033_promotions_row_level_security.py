"""Tenant isolation, lock 2, for promotions, the packages they cover, and price changes."""

from django.db import migrations

TABLES = ["members_promotion", "members_promotionpackage", "members_pricechange"]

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
    dependencies = [("members", "0032_promotions_and_price_changes")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
