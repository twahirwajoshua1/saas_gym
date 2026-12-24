"""
A lookup for "Send me my card link": the card links of one person, across gyms.

The form is used by someone who is not signed in, so no gym is chosen and
tenant isolation (lock 2) hides every member. Like app_gym_for_card, this small
function may answer exactly one question: which gyms have a member card for
this person, and what its token is. It is only called after the person's
confirmed email matched, and the answer only ever goes to that email.
"""

from django.db import migrations

APPLY = """
CREATE FUNCTION app_cards_for_person(pid bigint) RETURNS TABLE(gym_id bigint, card_token text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = public
    AS $$ SELECT gym_id, card_token FROM members_member
          WHERE person_id = pid AND card_token IS NOT NULL AND card_token <> ''
          ORDER BY gym_id $$;
REVOKE ALL ON FUNCTION app_cards_for_person(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app_cards_for_person(bigint) TO gymos_app;
"""

UNDO = "DROP FUNCTION IF EXISTS app_cards_for_person(bigint);"


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_database_role"),
        ("members", "0041_community_foundations"),
    ]

    operations = [migrations.RunSQL(APPLY, reverse_sql=UNDO)]
