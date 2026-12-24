"""A company's talks are seen and changed only in that company's own context."""

from django.db import migrations

COMPANY = "company_id = app_current_company_id()"

APPLY = f"""
ALTER TABLE corporate_companytalk ENABLE ROW LEVEL SECURITY;
CREATE POLICY company_only ON corporate_companytalk FOR ALL TO gymos_app
    USING ({COMPANY}) WITH CHECK ({COMPANY});
"""

UNDO = """
DROP POLICY IF EXISTS company_only ON corporate_companytalk;
ALTER TABLE corporate_companytalk DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("corporate", "0013_company_talks")]
    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
