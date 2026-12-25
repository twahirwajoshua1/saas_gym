"""Shop rows are visible only inside their gym; sales and stock moves are permanent."""

from django.db import migrations

ALL = ["shop_product", "shop_sale", "shop_saleline", "shop_salereversal", "shop_stockmove"]
PERMANENT = ["shop_sale", "shop_saleline", "shop_salereversal", "shop_stockmove"]

APPLY = "".join(
    f"""
ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON {t} FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id());
"""
    for t in ALL
) + "".join(
    f"""
CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON {t}
    FOR EACH ROW EXECUTE FUNCTION billing_records_are_permanent();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON {t}
    FOR EACH STATEMENT EXECUTE FUNCTION billing_records_are_permanent();
REVOKE UPDATE, DELETE, TRUNCATE ON {t} FROM gymos_app;
"""
    for t in PERMANENT
)
UNDO = "".join(
    f"""
GRANT UPDATE, DELETE ON {t} TO gymos_app;
DROP TRIGGER IF EXISTS no_truncate ON {t};
DROP TRIGGER IF EXISTS no_change ON {t};
"""
    for t in PERMANENT
) + "".join(
    f"DROP POLICY IF EXISTS gym_isolation ON {t}; ALTER TABLE {t} DISABLE ROW LEVEL SECURITY;"
    for t in ALL
)


class Migration(migrations.Migration):
    dependencies = [("shop", "0001_initial"), ("billing", "0002_permanent_and_isolated")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
