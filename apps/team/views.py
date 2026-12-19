"""Screens for managing the gym's staff. Owner only."""

import uuid

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.gyms.models import Branch, Role, StaffAssignment
from apps.gyms.permissions import OWNER_ONLY
from apps.gyms.tenancy import gym_required
from apps.team import services
from apps.team.forms import StaffForm


def _message(reason: str) -> str:
    return {
        "role_invalid": _("Choose a role."),
        "branch_invalid": _("Choose one of this gym's branches."),
        "phone_invalid": _("Enter a valid phone number, for example 0788 123 456."),
        "name_required": _("Enter the person's name."),
        "already_staff": _("This person already works at this gym."),
        "yourself": _("You cannot change or remove your own access."),
        "not_active": _("This person no longer works here. Add them again instead."),
        "last_owner": _("The gym must keep at least one owner. Make someone else owner first."),
    }.get(reason, _("This cannot be done."))


def _get_assignment(request, public_id) -> StaffAssignment:
    assignments = StaffAssignment.objects.for_gym(request.gym).select_related("person", "branch")
    return get_object_or_404(assignments, person__public_id=public_id)


def _looks_like_id(value: str) -> bool:
    """A filter in the address bar is somebody's typing, not an identifier."""
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


@gym_required(*OWNER_ONLY)
def staff_list(request):
    branches = Branch.objects.for_gym(request.gym).filter(is_active=True).order_by("name")
    wanted = request.GET.get("branch", "")
    branch = branches.filter(public_id=wanted).first() if _looks_like_id(wanted) else None
    role = request.GET.get("role", "")
    role = role if role in dict(Role.choices) else ""
    rows = services.staff_of(request.gym, branch=branch, role=role)
    return render(
        request,
        "team/staff_list.html",
        {
            "rows": rows,
            "branches": branches,
            "branch": branch,
            "roles": Role.choices,
            "role": role,
            "filtered": branch is not None or bool(role),
        },
    )


@gym_required(*OWNER_ONLY)
def staff_detail(request, public_id):
    """
    One person: who they are, how they sign in, what they do here, and where.
    The owner changes their role and branch, or removes them, from here.
    Their name and phone are theirs: the gym reads them but does not edit them,
    because the same person may work at another gym too.
    """
    assignment = _get_assignment(request, public_id)
    form = StaffForm(
        gym=request.gym,
        editing=True,
        initial={
            "role": assignment.role,
            "branch": assignment.branch.public_id if assignment.branch else None,
        },
    )
    return render(
        request,
        "team/staff_detail.html",
        {
            "row": services.staff_member(request.gym, assignment),
            "a": assignment,
            "form": form,
            "is_me": assignment.pk == request.assignment.pk,
        },
    )


@gym_required(*OWNER_ONLY)
def staff_add(request):
    form = StaffForm(request.POST or None, gym=request.gym)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            added = services.add_staff(
                by=request.assignment,
                full_name=data["full_name"],
                phone=data["phone"],
                role=data["role"],
                branch=data.get("branch"),
            )
        except services.StaffProblem as problem:
            form.add_error(None, _message(problem.reason))
        else:
            # Shown once, now. It is not stored anywhere readable.
            return render(request, "team/staff_added.html", {"added": added})
    return render(request, "team/staff_form.html", {"form": form})


@gym_required(*OWNER_ONLY)
def staff_edit(request, public_id):
    assignment = _get_assignment(request, public_id)
    initial = {
        "role": assignment.role,
        "branch": assignment.branch.public_id if assignment.branch else None,
        "can_post_for_gym": assignment.can_post_for_gym,
    }
    form = StaffForm(request.POST or None, gym=request.gym, editing=True, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            services.change_staff(
                by=request.assignment,
                assignment=assignment,
                role=form.cleaned_data["role"],
                branch=form.cleaned_data.get("branch"),
            )
            services.set_can_post_for_gym(
                by=request.assignment,
                assignment=assignment,
                allowed=form.cleaned_data["can_post_for_gym"],
            )
        except services.StaffProblem as problem:
            form.add_error(None, _message(problem.reason))
        else:
            messages.success(request, _("Changes saved."))
            return redirect("team:staff_detail", public_id=assignment.person.public_id)
    return render(request, "team/staff_form.html", {"form": form, "assignment": assignment})


@gym_required(*OWNER_ONLY)
@require_POST
def staff_remove(request, public_id):
    assignment = _get_assignment(request, public_id)
    try:
        services.remove_staff(by=request.assignment, assignment=assignment)
    except services.StaffProblem as problem:
        messages.error(request, _message(problem.reason))
    else:
        messages.success(
            request,
            _("%(name)s no longer has access to this gym.") % {"name": assignment.person.full_name},
        )
    return redirect("team:staff_list")
