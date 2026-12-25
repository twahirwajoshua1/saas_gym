"""
A gym keeps the list of a company that is not on Gym OS (decision 0069).

Until now only the platform created companies and only the company's own
officers changed its employee list. For a company a gym manages itself
(managed_by_gym), that gym may create it, read it, change its list, and write
its log. Nobody else gains anything. A small lookup function lets the shared
invitation link find which gym a company belongs to, and nothing more.
"""

from django.db import migrations

MANAGED = (
    "EXISTS (SELECT 1 FROM corporate_company co WHERE co.id = {table}.company_id "
    "AND co.managed_by_gym_id = app_current_gym_id())"
)

APPLY = f"""
CREATE POLICY company_gym_read ON corporate_company FOR SELECT TO gymos_app
    USING (managed_by_gym_id = app_current_gym_id());
CREATE POLICY company_gym_add ON corporate_company FOR INSERT TO gymos_app
    WITH CHECK (managed_by_gym_id = app_current_gym_id());
CREATE POLICY company_gym_change ON corporate_company FOR UPDATE TO gymos_app
    USING (managed_by_gym_id = app_current_gym_id())
    WITH CHECK (managed_by_gym_id = app_current_gym_id());

CREATE POLICY employee_gym_read ON corporate_employee FOR SELECT TO gymos_app
    USING ({MANAGED.format(table="corporate_employee")});
CREATE POLICY employee_gym_add ON corporate_employee FOR INSERT TO gymos_app
    WITH CHECK ({MANAGED.format(table="corporate_employee")});
CREATE POLICY employee_gym_change ON corporate_employee FOR UPDATE TO gymos_app
    USING ({MANAGED.format(table="corporate_employee")})
    WITH CHECK ({MANAGED.format(table="corporate_employee")});

CREATE POLICY log_gym_read ON corporate_companylogentry FOR SELECT TO gymos_app
    USING ({MANAGED.format(table="corporate_companylogentry")});
CREATE POLICY log_gym_add ON corporate_companylogentry FOR INSERT TO gymos_app
    WITH CHECK ({MANAGED.format(table="corporate_companylogentry")});

CREATE FUNCTION app_gym_for_company_invite(token text) RETURNS bigint
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = public
    AS $$ SELECT managed_by_gym_id FROM corporate_company
          WHERE invite_token = token AND token <> '' AND is_active $$;
REVOKE ALL ON FUNCTION app_gym_for_company_invite(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app_gym_for_company_invite(text) TO gymos_app;
"""

UNDO = """
DROP FUNCTION IF EXISTS app_gym_for_company_invite(text);
DROP POLICY IF EXISTS log_gym_add ON corporate_companylogentry;
DROP POLICY IF EXISTS log_gym_read ON corporate_companylogentry;
DROP POLICY IF EXISTS employee_gym_change ON corporate_employee;
DROP POLICY IF EXISTS employee_gym_add ON corporate_employee;
DROP POLICY IF EXISTS employee_gym_read ON corporate_employee;
DROP POLICY IF EXISTS company_gym_change ON corporate_company;
DROP POLICY IF EXISTS company_gym_add ON corporate_company;
DROP POLICY IF EXISTS company_gym_read ON corporate_company;
"""


class Migration(migrations.Migration):
    dependencies = [("corporate", "0015_paper_companies")]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
