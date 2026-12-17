"""
Two things for the company accounts change (decision 0037):

1. A gym's request to the platform team is the gym's own: it sees only its
   own, like an application request.
2. A gym finds a company by name when it starts a contract. The company
   table is closed to gyms, so a small database function hands back only the
   code, name and TIN of active companies whose name or code matches.
3. The company's administrator adds and changes its own logins, so the
   database lets an active administrator write officer rows of their own
   company, and nothing else. A gym still cannot touch them at all.
4. Every company that already exists needs one administrator, so someone at
   the company can manage logins from now on. Its longest-standing active
   officer becomes it.
"""

from django.db import migrations

APPLY = """
ALTER TABLE corporate_companyrequest ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_isolation ON corporate_companyrequest
    FOR ALL TO gymos_app
    USING (gym_id = app_current_gym_id())
    WITH CHECK (gym_id = app_current_gym_id());

CREATE FUNCTION corporate_companies_named(words text)
    RETURNS TABLE(code text, name text, tin text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = public
    AS $$ SELECT code::text, name::text, tin::text FROM corporate_company
          WHERE is_active AND length(trim(words)) >= 2
            AND (name ILIKE '%' || trim(words) || '%' OR code = upper(trim(words)))
          ORDER BY name LIMIT 8 $$;
REVOKE ALL ON FUNCTION corporate_companies_named(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION corporate_companies_named(text) TO gymos_app;

CREATE FUNCTION corporate_current_person_is_admin(company bigint) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = public
    AS $$ SELECT EXISTS (
        SELECT 1 FROM corporate_companyofficer
        WHERE company_id = company AND person_id = app_current_person_id()
          AND is_active AND is_admin
    ) $$;
REVOKE ALL ON FUNCTION corporate_current_person_is_admin(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION corporate_current_person_is_admin(bigint) TO gymos_app;

CREATE POLICY admin_adds_logins ON corporate_companyofficer FOR INSERT TO gymos_app
    WITH CHECK (company_id = app_current_company_id()
                AND corporate_current_person_is_admin(company_id));
CREATE POLICY admin_changes_logins ON corporate_companyofficer FOR UPDATE TO gymos_app
    USING (company_id = app_current_company_id()
           AND corporate_current_person_is_admin(company_id))
    WITH CHECK (company_id = app_current_company_id());

-- Creating a login writes "account created" to the platform's log (no gym).
-- A company's administrator may add exactly that entry through this function,
-- and still cannot read the log.
CREATE FUNCTION corporate_log_account_created(
    target text, summary text, person_public_id text
) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = public
    AS $$ INSERT INTO audit_auditentry
              (gym_id, actor_id, action, summary, target_type, target_id, details, created_at)
          SELECT NULL, app_current_person_id(), 'account.created', left(summary, 300),
                 'accounts.user', target,
                 jsonb_build_object('person', person_public_id, 'by_company', app_current_company_id()),
                 now()
          WHERE app_current_company_id() IS NOT NULL
            AND corporate_current_person_is_admin(app_current_company_id()) $$;
REVOKE ALL ON FUNCTION corporate_log_account_created(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION corporate_log_account_created(text, text, text) TO gymos_app;
"""

UNDO = """
DROP FUNCTION IF EXISTS corporate_log_account_created(text, text, text);
DROP POLICY IF EXISTS admin_changes_logins ON corporate_companyofficer;
DROP POLICY IF EXISTS admin_adds_logins ON corporate_companyofficer;
DROP FUNCTION IF EXISTS corporate_current_person_is_admin(bigint);
DROP FUNCTION IF EXISTS corporate_companies_named(text);
DROP POLICY IF EXISTS gym_isolation ON corporate_companyrequest;
ALTER TABLE corporate_companyrequest DISABLE ROW LEVEL SECURITY;
"""


def first_admins(apps, schema_editor):
    Officer = apps.get_model("corporate", "CompanyOfficer")
    seen = set()
    for officer in Officer.objects.filter(is_active=True).order_by(
        "company_id", "created_at", "id"
    ):
        if officer.company_id not in seen:
            seen.add(officer.company_id)
            Officer.objects.filter(pk=officer.pk).update(is_admin=True)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_database_role"),
        ("audit", "0002_permanent_and_isolated"),
        ("corporate", "0009_company_admin_and_requests"),
    ]

    operations = [
        migrations.RunSQL(APPLY, reverse_sql=UNDO),
        migrations.RunPython(first_admins, migrations.RunPython.noop),
    ]
