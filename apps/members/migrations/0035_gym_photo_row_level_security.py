"""Tenant isolation, lock 2, for the gym's own photos."""

from django.db import migrations

APPLY = """
ALTER TABLE members_gymphoto ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON members_gymphoto
    FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id())
    WITH CHECK (gym_id = app_current_gym_id());
"""

UNDO = """
DROP POLICY IF EXISTS gym_isolation ON members_gymphoto;
ALTER TABLE members_gymphoto DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("members", "0034_brand_colour_logo_photos")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
