"""Lock 2 for photos members send of themselves."""

from django.db import migrations

APPLY = """
ALTER TABLE members_photochangerequest ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON members_photochangerequest
    FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id())
    WITH CHECK (gym_id = app_current_gym_id());
"""

UNDO = """
DROP POLICY IF EXISTS gym_isolation ON members_photochangerequest;
ALTER TABLE members_photochangerequest DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0001_database_role"), ("members", "0045_photo_change_requests")]
    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
