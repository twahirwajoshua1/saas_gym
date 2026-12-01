"""
The two numbers the officer's menu carries.

They sit in a context processor because the menu is on every page of the
portal, and a count that only some pages passed would blink on and off.
"""

from apps.corporate import services


def company_counts(request):
    officer = getattr(request, "officer", None)
    if officer is None:
        return {}
    company = officer.company
    # Only what the officer can act on: a questioned visit is the gym's turn.
    waiting = [item for item in services.to_verify(company) if not item.waiting_on_gym]
    return {
        "company_to_verify": len(waiting),
        "company_unread": services.unseen_count(officer),
    }
