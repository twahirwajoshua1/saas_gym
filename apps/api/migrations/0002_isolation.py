"""Keys are visible only inside their gym; a small lookup finds a key's gym from its hash."""

from django.db import migrations

APPLY = """
ALTER TABLE api_apikey ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON api_apikey FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id());
CREATE FUNCTION app_gym_for_api_key(digest text) RETURNS bigint
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = public
    AS $$ SELECT gym_id FROM api_apikey WHERE key_hash = digest AND revoked_at IS NULL $$;
REVOKE ALL ON FUNCTION app_gym_for_api_key(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app_gym_for_api_key(text) TO gymos_app;
"""
UNDO = """
DROP FUNCTION IF EXISTS app_gym_for_api_key(text);
DROP POLICY IF EXISTS gym_isolation ON api_apikey;
ALTER TABLE api_apikey DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("api", "0001_initial")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
