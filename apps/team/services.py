"""
Business rules for managing a gym's staff. Owner only.

This module joins three others: people (who the person is), gyms (their role
at this gym) and accounts (their login). It sits above gyms and accounts in
the import rules because neither of those may use the other.

Two protections matter here:

- A gym always keeps at least one active owner, and owners cannot remove or
  demote themselves, so nobody can lock a gym out by mistake.
- A login belongs to a person, not to a gym, so only the platform
  administrator resets passwords (see apps/platformadmin). An owner adds staff
  and sees their usernames, but cannot take over an account used elsewhere.
"""

from dataclasses import dataclass

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q

from apps.accounts import services as accounts
from apps.accounts.models import User
from apps.audit import services as audit
from apps.gyms import services as gyms
from apps.gyms.models import Branch, Gym, Role, StaffAssignment
from apps.gyms.permissions import FRONT_DESK_ROLES, OWNER_ONLY, require_role
from apps.people import services as people
from apps.people.phones import InvalidPhoneNumber, normalize_phone


class StaffProblem(Exception):
    """Something about the request cannot be done. `reason` says what."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass
class StaffRow:
    assignment: StaffAssignment
    has_login: bool
    last_login: object
    username: str = ""


@dataclass
class AddedStaff:
    assignment: StaffAssignment
    temporary_password: str | None  # None when the person already had a login
    reactivated: bool = False


def staff_of(gym: Gym, *, branch: Branch | None = None, role: str = "") -> list[StaffRow]:
    """
    Everyone who works or worked at the gym, active first, then by name.

    A manager with four branches and thirty staff needs to narrow it down, so
    the list can be cut to one branch or one role. Staff who work at every
    branch (no branch of their own) show whichever branch is asked for: they
    are at that branch too.
    """
    assignments = StaffAssignment.objects.for_gym(gym).select_related("person", "branch")
    if branch is not None:
        assignments = assignments.filter(Q(branch=branch) | Q(branch__isnull=True))
    if role:
        assignments = assignments.filter(role=role)
    assignments = list(assignments.order_by("-is_active", "person__full_name"))
    users = {
        u.person_id: u
        for u in User.objects.filter(person_id__in=[a.person_id for a in assignments])
    }
    return [
        StaffRow(
            assignment=a,
            has_login=a.person_id in users,
            username=users[a.person_id].username if a.person_id in users else "",
            last_login=users[a.person_id].last_login if a.person_id in users else None,
        )
        for a in assignments
    ]


def staff_member(gym: Gym, assignment: StaffAssignment) -> StaffRow:
    """One person's row, for their own page: their login, username and last sign-in."""
    user = User.objects.filter(person_id=assignment.person_id).first()
    return StaffRow(
        assignment=assignment,
        has_login=user is not None,
        username=user.username if user else "",
        last_login=user.last_login if user else None,
    )


def _check_branch(by: StaffAssignment, role: str, branch: Branch | None) -> Branch | None:
    if role not in Role.values:
        raise StaffProblem("role_invalid")
    if role == Role.OWNER:
        return None
    if branch is not None and branch.gym_id != by.gym_id:
        raise StaffProblem("branch_invalid")
    return branch


@transaction.atomic
def add_staff(
    *, by: StaffAssignment, full_name: str, phone: str, role: str, branch: Branch | None = None
) -> AddedStaff:
    """
    Give someone a role at the gym, with a login.

    If they have no login yet, one is created with a temporary password that is
    returned (to be shown once) and must be changed at the first sign-in. If
    they worked here before, their access is given back.
    """
    require_role(by, OWNER_ONLY)
    branch = _check_branch(by, role, branch)
    try:
        standard_phone = normalize_phone(phone)
    except InvalidPhoneNumber:
        raise StaffProblem("phone_invalid") from None

    person = people.find_person_by_phone(standard_phone)
    if person is None:
        try:
            person = people.create_person(full_name=full_name, phone=standard_phone)
        except people.InvalidPersonDetails:
            raise StaffProblem("name_required") from None

    existing = StaffAssignment.objects.for_gym(by.gym).filter(person=person).first()
    if existing is not None and existing.is_active:
        raise StaffProblem("already_staff")
    if existing is not None:
        assignment = gyms.change_staff(
            assignment=existing, role=role, branch=branch, actor=by.person, reactivate=True
        )
        reactivated = True
    else:
        assignment = gyms.assign_staff(
            gym=by.gym, person=person, role=role, branch=branch, actor=by.person
        )
        reactivated = False

    password = None
    if not User.objects.filter(person=person).exists():
        password = accounts.generate_temporary_password()
        accounts.create_user_account(
            person=person, password=password, actor=by.person, gym=by.gym, temporary=True
        )
    return AddedStaff(assignment=assignment, temporary_password=password, reactivated=reactivated)


def _not_yourself(by: StaffAssignment, assignment: StaffAssignment) -> None:
    if assignment.gym_id != by.gym_id:
        raise PermissionDenied("That staff member belongs to a different gym.")
    if assignment.pk == by.pk:
        raise StaffProblem("yourself")


@transaction.atomic
def change_staff(
    *, by: StaffAssignment, assignment: StaffAssignment, role: str, branch: Branch | None
) -> StaffAssignment:
    """Change someone's role or branch. Owner only, not for yourself."""
    require_role(by, OWNER_ONLY)
    _not_yourself(by, assignment)
    if not assignment.is_active:
        raise StaffProblem("not_active")
    branch = _check_branch(by, role, branch)
    if assignment.role == Role.OWNER and role != Role.OWNER:
        if gyms.other_active_owners(assignment) == 0:
            raise StaffProblem("last_owner")
    return gyms.change_staff(assignment=assignment, role=role, branch=branch, actor=by.person)


@transaction.atomic
def set_can_post_for_gym(
    *, by: StaffAssignment, assignment: StaffAssignment, allowed: bool
) -> StaffAssignment:
    """Let a staff member post in the community as the gym, or take it away. Owner only."""
    require_role(by, OWNER_ONLY)
    if assignment.gym_id != by.gym_id:
        raise PermissionDenied("That person works at a different gym.")
    if assignment.can_post_for_gym == bool(allowed):
        return assignment
    assignment.can_post_for_gym = bool(allowed)
    assignment.save(update_fields=["can_post_for_gym"])
    audit.record(
        action="staff.post_for_gym_changed",
        summary=(
            f"{assignment.person.full_name} "
            f"{'may now post' if allowed else 'may no longer post'} for the gym in the community"
        ),
        gym=by.gym,
        actor=by.person,
        target=assignment,
    )
    return assignment


@transaction.atomic
def remove_staff(*, by: StaffAssignment, assignment: StaffAssignment) -> None:
    """Take away someone's access. Owner only, not for yourself. History is kept."""
    require_role(by, OWNER_ONLY)
    _not_yourself(by, assignment)
    if not assignment.is_active:
        return
    if assignment.role == Role.OWNER and gyms.other_active_owners(assignment) == 0:
        raise StaffProblem("last_owner")
    gyms.remove_staff(assignment=assignment, actor=by.person)


def add_trainer(
    *, by: StaffAssignment, full_name: str, phone: str, branch: Branch | None = None
) -> StaffAssignment:
    """
    Put a trainer on the books without giving them a login. Front-desk roles.

    The desk usually knows a new trainer before the owner gets round to the
    paperwork, and until the trainer exists nobody can put them on the
    timetable or book a massage with them. So the receptionist may add them.

    What the receptionist cannot do is let them in: no account is created, so
    there is no way to sign in as this person. A way into the system stays the
    owner's to give, on the staff page. Giving the desk that power would mean
    a receptionist could make themselves another account.
    """
    require_role(by, FRONT_DESK_ROLES)
    try:
        standard_phone = normalize_phone(phone)
    except InvalidPhoneNumber:
        raise StaffProblem("phone_invalid") from None

    person = people.find_person_by_phone(standard_phone)
    if person is None:
        try:
            person = people.create_person(full_name=full_name, phone=standard_phone)
        except people.InvalidPersonDetails:
            raise StaffProblem("name_required") from None

    existing = StaffAssignment.objects.for_gym(by.gym).filter(person=person).first()
    if existing is not None and existing.is_active:
        raise StaffProblem("already_staff")

    where = branch if branch is not None else by.branch
    if existing is not None:
        return gyms.change_staff(
            assignment=existing,
            role=Role.TRAINER,
            branch=where,
            actor=by.person,
            reactivate=True,
        )
    return gyms.assign_staff(
        gym=by.gym, person=person, role=Role.TRAINER, branch=where, actor=by.person
    )
