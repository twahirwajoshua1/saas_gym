"""
Isolation and permanence for the contract steps (decision 0052).

  * Contract history (ContractRevision): read and added by either side,
    never changed or deleted.
  * Bill verifications: read by either side, added only by the company,
    never changed or deleted.
  * A company may now open a contract itself, but only as "opened" (waiting
    for the gym's prices); the gym still writes every price.
  * corporate_gyms_open() lists the gyms a company can open a contract with:
    active gyms that switched corporate wellness on. Only names come back.
"""

from django.db import migrations

GYM = "gym_id = app_current_gym_id()"
COMPANY = "company_id = app_current_company_id()"
EITHER = f"({GYM} OR {COMPANY})"

APPLY = f"""
ALTER TABLE corporate_contractrevision ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON corporate_contractrevision FOR SELECT TO gymos_app USING {EITHER};
CREATE POLICY add_rows ON corporate_contractrevision FOR INSERT TO gymos_app WITH CHECK {EITHER};
CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON corporate_contractrevision
    FOR EACH ROW EXECUTE FUNCTION corporate_records_are_permanent();

ALTER TABLE corporate_billverification ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON corporate_billverification FOR SELECT TO gymos_app USING {EITHER};
CREATE POLICY add_rows ON corporate_billverification FOR INSERT TO gymos_app
    WITH CHECK ({COMPANY});
CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON corporate_billverification
    FOR EACH ROW EXECUTE FUNCTION corporate_records_are_permanent();

CREATE POLICY company_opens ON corporate_contract FOR INSERT TO gymos_app
    WITH CHECK ({COMPANY} AND status = 'opened');

CREATE FUNCTION corporate_gyms_open() RETURNS TABLE(id bigint, name text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = public
    AS $$ SELECT g.id, g.name::text FROM gyms_gym g
          WHERE g.is_active AND EXISTS (
              SELECT 1 FROM modules_moduleactivation m
              WHERE m.gym_id = g.id AND m.module = 'corporate_wellness' AND m.is_active)
          ORDER BY g.name $$;
REVOKE ALL ON FUNCTION corporate_gyms_open() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION corporate_gyms_open() TO gymos_app;
"""

UNDO = """
DROP FUNCTION IF EXISTS corporate_gyms_open();
DROP POLICY IF EXISTS company_opens ON corporate_contract;
DROP TRIGGER IF EXISTS no_change ON corporate_billverification;
DROP POLICY IF EXISTS add_rows ON corporate_billverification;
DROP POLICY IF EXISTS gym_isolation ON corporate_billverification;
ALTER TABLE corporate_billverification DISABLE ROW LEVEL SECURITY;
DROP TRIGGER IF EXISTS no_change ON corporate_contractrevision;
DROP POLICY IF EXISTS add_rows ON corporate_contractrevision;
DROP POLICY IF EXISTS gym_isolation ON corporate_contractrevision;
ALTER TABLE corporate_contractrevision DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("corporate", "0011_contract_steps_suspend_end_verified"),
        ("modules", "0002_row_level_security"),
    ]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
