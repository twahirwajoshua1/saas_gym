"""Lock 2 for the coaches helping with a class."""

from django.db import migrations

APPLY = """
ALTER TABLE classes_classcoach ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON classes_classcoach
    FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id())
    WITH CHECK (gym_id = app_current_gym_id());
"""

UNDO = """
DROP POLICY IF EXISTS gym_isolation ON classes_classcoach;
ALTER TABLE classes_classcoach DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0001_database_role"), ("classes", "0005_class_coaches")]
    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
